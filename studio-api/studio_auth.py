import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache
from urllib.parse import urlencode, urlsplit
from uuid import UUID, uuid4

import httpx
import jwt
from cryptography.fernet import Fernet
from sqlalchemy import Column, DateTime, LargeBinary, String, Table, UniqueConstraint, delete, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import store
import provider_registry as registry


ROLES = {
    "Admin": frozenset({"read", "write", "review", "publish", "admin"}),
    "Editor": frozenset({"read", "write", "review"}),
    "Author": frozenset({"read", "write"}),
    "Publisher": frozenset({"read", "write", "review", "publish"}),
    "Reader": frozenset({"read"}),
}
SESSION_SECONDS = 8 * 3600
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
USERS = Table(
    "studio_users", store.schema,
    Column("id", String(36), primary_key=True),
    Column("provider", String(16), nullable=False),
    Column("subject", String(255), nullable=False),
    Column("display_name", String(200), nullable=False),
    Column("role", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("provider", "subject"),
)
SESSIONS = Table(
    "studio_login_sessions", store.schema,
    Column("token_hash", String(64), primary_key=True),
    Column("user_id", String(36), nullable=False, index=True),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
)
LOGIN_ATTEMPTS = Table(
    "studio_login_attempts", store.schema,
    Column("state_hash", String(64), primary_key=True),
    Column("browser_hash", String(64), nullable=False),
    Column("provider", String(16), nullable=False),
    Column("context", LargeBinary, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
)
AUTH_AUDIT = Table(
    "studio_auth_audit", store.schema,
    Column("id", String(36), primary_key=True),
    Column("actor", String(36)),
    Column("target", String(36), nullable=False),
    Column("event", String(40), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


class AuthError(ValueError):
    pass


@dataclass(frozen=True)
class Principal:
    id: str
    name: str
    role: str
    provider: str

    @property
    def permissions(self):
        return ROLES[self.role]

    def view(self):
        return {"id":self.id, "name":self.name, "role":self.role, "provider":self.provider,
                "permissions":sorted(self.permissions)}


@dataclass(frozen=True)
class Provider:
    client_id: str
    secret: str
    authorization: str
    token: str
    issuer: str | tuple = ""
    jwks: str = ""
    tenant: str = ""
    name: str = ""
    scopes: str = ""
    userinfo: str = ""
    claim: str = "sub"
    redirect_url: str = ""
    managed: bool = False
    binding: str = ""
    identity_prefix: str = ""


def mode():
    if os.getenv("STUDIO_MODE") == "production":
        return "sso"
    return os.getenv("STUDIO_AUTH_MODE", "local")


def effective_mode():
    return "sso" if mode()=="sso" or registry.flag("require_sso") else "local"


def origin():
    value = os.getenv("STUDIO_SSO_ORIGIN", "http://127.0.0.1:3001").rstrip("/")
    parsed = urlsplit(value)
    local = parsed.hostname in {"127.0.0.1", "localhost", "::1"} and os.getenv("STUDIO_MODE") != "production"
    if ((parsed.scheme != "https" and not (parsed.scheme == "http" and local)) or not parsed.hostname or
        parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path):
        raise AuthError("Configure the studio’s HTTPS origin.")
    return value


def provider_config(provider):
    try:
        item,secret,managed=registry.get("auth",provider,with_secret=True)
        if not item or not item.enabled or not item.client_id or not secret:
            return None
        issuer=registry.materialize(item.issuer,item) if item.protocol=="oidc" else ""
        tenant=str(UUID(item.tenant_id)) if provider=="entra" else ""
        binding=registry.fingerprint(item,("client_id","authorization_endpoint","token_endpoint","issuer","jwks_endpoint",
                                           "userinfo_endpoint","subject_claim","tenant_id","redirect_url","scopes"))
        trust_fields=("authorization_endpoint","token_endpoint","issuer","jwks_endpoint","userinfo_endpoint","subject_claim")
        identity=""
        preset=registry.AUTH_PRESETS.get(provider)
        if not preset or any(getattr(preset,key)!=getattr(item,key) for key in trust_fields):
            identity=registry.fingerprint(item,trust_fields)[:24]+":"
        return Provider(item.client_id,secret,registry.materialize(item.authorization_endpoint,item),
            registry.materialize(item.token_endpoint,item),
            (issuer,"accounts.google.com") if provider=="google" and issuer=="https://accounts.google.com" else issuer,
            registry.materialize(item.jwks_endpoint,item),tenant,item.name,item.scopes,
            registry.materialize(item.userinfo_endpoint,item),item.subject_claim,
            registry.callback_url("auth",provider,item,origin()),managed,binding,identity)
    except (ValueError,registry.RegistryError):
        return None


def advertised_providers():
    return [{"id":slug,"label":config.name} for slug in registry.slug_list("auth") if (config:=provider_config(slug))]


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _token_valid(token):
    return bool(token and TOKEN_PATTERN.fullmatch(token))


def _attempt_cipher():
    secret = os.getenv("STUDIO_API_KEY", "")
    if len(secret) < 32:
        raise AuthError("SSO requires a dedicated API key with at least 32 characters.")
    return Fernet(base64.urlsafe_b64encode(hmac.digest(secret.encode(), b"studio SSO attempt v1", "sha256")))


def begin(provider, browser):
    config = provider_config(provider)
    if not config or not _token_valid(browser):
        raise AuthError("This sign-in provider is unavailable.")
    verifier, nonce, state = (secrets.token_urlsafe(32) for _ in range(3))
    callback=config.redirect_url
    context = _attempt_cipher().encrypt(json.dumps({"verifier":verifier,"nonce":nonce,"callback":callback,"binding":config.binding}).encode())
    with store.engine.begin() as connection:
        connection.execute(delete(LOGIN_ATTEMPTS).where(LOGIN_ATTEMPTS.c.expires_at <= store.now()))
        connection.execute(insert(LOGIN_ATTEMPTS).values(state_hash=_digest(state), browser_hash=_digest(browser),
            provider=provider, context=context, expires_at=store.now()+timedelta(minutes=10)))
    params = {"client_id":config.client_id, "redirect_uri":callback, "response_type":"code", "state":state,
              "code_challenge":base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("="),
              "code_challenge_method":"S256"}
    params["scope"]=config.scopes
    if config.issuer:
        params["nonce"]=nonce
    return config.authorization+("&" if "?" in config.authorization else "?")+urlencode(params)


def _client():
    return httpx.Client(timeout=12, follow_redirects=False, trust_env=False)


@lru_cache(maxsize=8)
def _key_set(url):
    return jwt.PyJWKClient(url, lifespan=300, timeout=10)


def _oidc_identity(provider, config, encoded, nonce):
    header = jwt.get_unverified_header(encoded)
    if header.get("alg") != "RS256" or not header.get("kid"):
        raise AuthError("Unexpected identity token signature.")
    if config.managed:
        keys=registry.request_json("GET",config.jwks).get("keys",[])
        matching=[entry for entry in keys if entry.get("kid")==header["kid"] and entry.get("kty")=="RSA"]
        if len(matching)!=1:
            raise AuthError("The provider did not return a matching signing key.")
        key=jwt.PyJWK.from_dict(matching[0],algorithm="RS256").key
    else:
        key = _key_set(config.jwks).get_signing_key_from_jwt(encoded).key
    claims = jwt.decode(encoded, key, algorithms=["RS256"], issuer=config.issuer, audience=config.client_id,
                        leeway=30, options={"require":["exp","iat","iss","aud","sub","nonce"]})
    if not isinstance(claims["nonce"], str) or not hmac.compare_digest(claims["nonce"], nonce):
        raise AuthError("This identity token belongs to another sign-in.")
    audience = claims["aud"]
    if (claims.get("azp") and claims["azp"] != config.client_id) or (isinstance(audience,list) and len(audience)>1 and claims.get("azp")!=config.client_id):
        raise AuthError("Unexpected identity token audience.")
    if provider == "entra":
        if claims.get("tid") != config.tenant or not claims.get("oid"):
            raise AuthError("This identity belongs to a different Entra tenant.")
        subject = f"{config.tenant}:{UUID(claims['oid'])}"
    else:
        subject = claims.get(config.claim)
    if not isinstance(subject,str) or not subject:
        raise AuthError("The identity token is missing its configured identifier.")
    return subject, claims.get("name") or config.name+" user"


def _identity(provider, config, context, code):
    def fetch(method,url,**options):
        if config.managed:
            return registry.request_json(method,url,**options)
        with _client() as client:
            response=client.request(method,url,**options)
            response.raise_for_status()
            return response.json()
    payload=fetch("POST",config.token,headers={"Accept":"application/json"},data={
            "grant_type":"authorization_code","client_id":config.client_id,"client_secret":config.secret,
            "redirect_uri":context["callback"],"code_verifier":context["verifier"],"code":code,
        })
    if config.issuer:
        subject,name=_oidc_identity(provider,config,payload["id_token"],context["nonce"])
        if config.userinfo:
            user=fetch("GET",config.userinfo,headers={"Authorization":"Bearer "+payload["access_token"]})
            claims=jwt.decode(payload["id_token"],options={"verify_signature":False})
            if user.get("sub")!=claims["sub"]:
                raise AuthError("The provider changed the user identity.")
            name=user.get("name") or name
        return subject,name
    user=fetch("GET",config.userinfo,headers={"Authorization":"Bearer "+payload["access_token"],"Accept":"application/json"})
    identifier=user.get(config.claim)
    if type(identifier) not in (str,int) or not identifier:
        raise AuthError("The provider did not return a stable account identity.")
    return str(identifier),user.get("name") or user.get("login") or config.name+" user"


def _register(provider, subject, display_name):
    if not isinstance(subject,str) or not 1 <= len(subject) <= 255:
        raise AuthError("The provider did not return a usable identity.")
    scope = (USERS.c.provider == provider) & (USERS.c.subject == subject)
    with store.engine.begin() as connection:
        upsert = postgres_insert if store.engine.dialect.name == "postgresql" else sqlite_insert
        statement = upsert(USERS).values(id=str(uuid4()),provider=provider,subject=subject,
            display_name=str(display_name)[:200],role="Reader",created_at=store.now()).on_conflict_do_nothing(
            index_elements=[USERS.c.provider, USERS.c.subject])
        connection.execute(statement)
        return connection.execute(select(USERS.c.id).where(scope)).scalar_one()


def new_session(user_id):
    token = secrets.token_urlsafe(32)
    with store.engine.begin() as connection:
        connection.execute(delete(SESSIONS).where(SESSIONS.c.expires_at <= store.now()))
        connection.execute(insert(SESSIONS).values(token_hash=_digest(token),user_id=user_id,
                                                   expires_at=store.now()+timedelta(seconds=SESSION_SECONDS)))
    return token


def finish(provider, browser, state, code):
    config = provider_config(provider)
    if not config or not _token_valid(state) or not _token_valid(browser):
        raise AuthError("This sign-in session is invalid.")
    with store.engine.begin() as connection:
        saved = connection.execute(delete(LOGIN_ATTEMPTS).where(LOGIN_ATTEMPTS.c.state_hash == _digest(state),
            LOGIN_ATTEMPTS.c.provider == provider, LOGIN_ATTEMPTS.c.browser_hash == _digest(browser),
            LOGIN_ATTEMPTS.c.expires_at > store.now()).returning(LOGIN_ATTEMPTS.c.context)).scalar_one_or_none()
    if not saved or not code:
        raise AuthError("Sign-in expired or was cancelled.")
    context = json.loads(_attempt_cipher().decrypt(saved))
    if context.get("binding")!=config.binding:
        raise AuthError("Provider settings changed. Start sign-in again.")
    subject, name = _identity(provider,config,context,code)
    return new_session(_register(provider,config.identity_prefix+subject,name))


def principal(token):
    if not _token_valid(token):
        return Principal(os.getenv("STUDIO_TENANT","local"),"Local workspace","Admin","local") if effective_mode()=="local" else None
    query = select(USERS.c.id,USERS.c.display_name,USERS.c.role,USERS.c.provider).join(SESSIONS,SESSIONS.c.user_id == USERS.c.id).where(
        SESSIONS.c.token_hash == _digest(token),SESSIONS.c.expires_at > store.now())
    with store.engine.connect() as connection:
        row = connection.execute(query).first()
    return Principal(*row) if row else None


def revoke(token):
    if _token_valid(token):
        with store.engine.begin() as connection:
            connection.execute(delete(SESSIONS).where(SESSIONS.c.token_hash == _digest(token)))


def may_publish(user_id):
    if effective_mode()=="local" and user_id==os.getenv("STUDIO_TENANT","local"):
        return True
    with store.engine.connect() as connection:
        role = connection.execute(select(USERS.c.role).where(USERS.c.id == user_id)).scalar_one_or_none()
    return "publish" in ROLES.get(role, ())


def list_users():
    with store.engine.connect() as connection:
        rows = connection.execute(select(USERS.c.id,USERS.c.display_name,USERS.c.role,USERS.c.provider)
                                  .order_by(USERS.c.display_name,USERS.c.id)).mappings()
        return [dict(row) for row in rows]


def can_bootstrap():
    with store.engine.connect() as connection:
        return connection.execute(select(USERS.c.id).where(USERS.c.role=="Admin").limit(1)).first() is None


def assign_role(user_id, role, actor=None, bootstrap=False):
    if role not in ROLES:
        raise AuthError("Choose a supported role.")
    with store.engine.begin() as connection:
        if store.engine.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(38146620)"))
        else:
            connection.execute(update(USERS).where(USERS.c.id == user_id).values(role=USERS.c.role))
        rows = {identifier:current for identifier,current in connection.execute(select(USERS.c.id,USERS.c.role))}
        if bootstrap and (role!="Admin" or "Admin" in rows.values()):
            raise AuthError("The local workspace can only appoint the first administrator.")
        if actor and not bootstrap and rows.get(actor) != "Admin":
            raise AuthError("Administrator access required.")
        if user_id not in rows:
            raise AuthError("User not found.")
        if rows[user_id] == "Admin" and role != "Admin" and list(rows.values()).count("Admin") == 1:
            raise AuthError("Keep at least one administrator.")
        connection.execute(update(USERS).where(USERS.c.id == user_id).values(role=role))
        connection.execute(insert(AUTH_AUDIT).values(id=str(uuid4()),actor=actor,target=user_id,
                                                     event="role:"+role,created_at=store.now()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Grant a Studio role from the database administrator’s shell.")
    cli.add_argument("--user-id", required=True, type=UUID)
    cli.add_argument("--role", choices=ROLES, default="Admin")
    args = cli.parse_args()
    store.init_db()
    try:
        assign_role(str(args.user_id), args.role)
    except AuthError as exc:
        cli.error(str(exc))
    print("Role assigned.")
