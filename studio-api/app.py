import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from hmac import compare_digest
from typing import Annotated, Literal, get_args
from uuid import UUID, uuid4

import httpx
import jwt
from cryptography.fernet import InvalidToken
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from redis import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy import insert, update

import publishing
import article_library
import reader_engagement
import reader_experience
import publishing_accounts
import provider_registry as registry
import section_diagrams
import article_improvement
import diagram_studio
import diagram_rendering
import references
import research
import store
import studio_auth
import telemetry
import worker
import workflow
from article_state import ArticleStateManager, checkpoints, recover_interrupted_articles
from agents import ideation_agent, thought_leadership_engine, visual_content_agent
from agents.educational_editorial import ArticlePreferences, Audience, AuthorProfile, MODES

TENANT = os.getenv("STUDIO_TENANT", "local")
MODE = os.getenv("STUDIO_MODE", "local")
TOKEN = os.getenv("STUDIO_API_KEY", "")
local_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio")
idea_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ideas")
publication_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="publishing")
redis = Redis.from_url(store.REDIS_URL, socket_timeout=3) if store.REDIS_URL else None
logger = logging.getLogger("uvicorn.error")
telemetry.configure()


@asynccontextmanager
async def lifespan(app):
    if len(TOKEN)<32:
        raise RuntimeError("Set a dedicated STUDIO_API_KEY with at least 32 characters.")
    if MODE == "production" and (not store.REDIS_URL or not store.DATABASE_URL.startswith("postgresql+") or not workflow.vectors.URL):
        raise RuntimeError("Production requires PostgreSQL, Redis, and Qdrant.")
    if studio_auth.mode() not in {"local","sso"}:
        raise RuntimeError("Choose local or sso for STUDIO_AUTH_MODE.")
    if studio_auth.mode() == "sso":
        studio_auth.origin()
    store.init_db()
    registry.seed()
    if not redis:
        recover_interrupted_articles()
        store.fail_interrupted_local_jobs()
        article_improvement.recover_local()
        ideation_agent.recover_local_runs()
        thought_leadership_engine.recover_local()
        publishing.recover_local_publications()
        scheduler = asyncio.create_task(local_publish_schedule())
        try:
            yield
        finally:
            scheduler.cancel()
            await asyncio.gather(scheduler, return_exceptions=True)
    else:
        yield


async def local_publish_schedule():
    while True:
        await asyncio.sleep(15)
        try:
            await asyncio.get_running_loop().run_in_executor(publication_executor, publishing.publish_due)
        except Exception:
            logger.exception("Local publishing scheduler failed.")


app = FastAPI(title="Technical Content Studio", version="1.0.0", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def redact_account_validation(request: Request, exc: RequestValidationError):
    if request.url.path.startswith(("/v1/connections/","/v1/admin/providers/")):
        return JSONResponse({"detail":"Check the connection fields."}, status_code=422, headers={"Cache-Control":"no-store"})
    return await request_validation_exception_handler(request, exc)


@app.middleware("http")
async def measure(request: Request, call_next):
    start = time.perf_counter()
    with telemetry.tracer.start_as_current_span(f"studio {request.method}") as span:
        response = await call_next(request)
        route = request.scope.get("route")
        span.set_attribute("http.route", getattr(route, "path", "unknown"))
        span.set_attribute("http.response.status_code", response.status_code)
    if request.url.path.startswith(("/v1/","/api/")) and request.headers.get("X-Studio-Session"):
        response.headers["Cache-Control"] = "private, no-store"
    logger.info("studio.request method=%s route=%s status=%d elapsed_ms=%.1f", request.method, getattr(route, "path", "unknown"), response.status_code, (time.perf_counter() - start) * 1000)
    return response


def service_access(key: Annotated[str | None, Header(alias="X-Studio-Key")] = None):
    if not key or not compare_digest(key.encode(), TOKEN.encode()):
        raise HTTPException(401, "Studio authentication required.")


ServiceAccess = Annotated[None, Depends(service_access)]
SessionToken = Annotated[str | None, Header(alias="X-Studio-Session")]
OAuthBrowser = Annotated[str, Header(alias="X-Studio-OAuth-Browser")]


def session_user(request: Request, _: ServiceAccess, session: SessionToken = None):
    user = studio_auth.principal(session)
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    request.state.user = user
    return user


SignedIn = Annotated[studio_auth.Principal, Depends(session_user)]


def require(user, permission):
    if permission not in user.permissions:
        raise HTTPException(403, "Your role does not allow this action.")
    return user.id


def authorize(request: Request, user: SignedIn):
    path = request.url.path
    method = request.method
    if path.endswith("/reading") and path.startswith("/v1/jobs/"):
        return require(user, "read")
    if path.startswith("/v1/connections") or (
        path.startswith("/v1/publications/") and path.rsplit("/",1)[-1] in {"publish","metrics","feedback","schedule","unschedule"}
    ):
        return require(user, "publish")
    if path.endswith("/source") and path.startswith("/v1/diagrams/"):
        return require(user, "review")
    return require(user, "read" if method in {"GET","HEAD"} else "write")


Tenant = Annotated[str, Depends(authorize)]


@app.get("/v1/auth/session")
def auth_session(_: ServiceAccess, session: SessionToken = None):
    user = studio_auth.principal(session)
    return {"mode":studio_auth.effective_mode(),"user":user.view() if user else None,"providers":studio_auth.advertised_providers(),
            "bootstrap_roles":bool(user and user.provider=="local" and studio_auth.can_bootstrap())}


@app.post("/v1/auth/{provider}/authorize")
def auth_begin(provider: str, _: ServiceAccess, browser: OAuthBrowser = ""):
    try:
        return {"authorization_url":studio_auth.begin(provider,browser)}
    except studio_auth.AuthError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/v1/auth/{provider}/callback")
def auth_finish(provider: str, _: ServiceAccess, browser: OAuthBrowser = "", state: str = "",
                code: str = "", session: SessionToken = None):
    headers = {"Cache-Control":"no-store","Referrer-Policy":"no-referrer"}
    try:
        token = studio_auth.finish(provider,browser,state,code)
    except (httpx.HTTPError, jwt.PyJWTError, InvalidToken, ValueError, KeyError):
        return RedirectResponse("/?signin=failed",status_code=303,headers=headers)
    studio_auth.revoke(session)
    response = RedirectResponse("/",status_code=303,headers=headers)
    response.set_cookie("studio_session",token,max_age=studio_auth.SESSION_SECONDS,httponly=True,
                        secure=studio_auth.origin().startswith("https:"),samesite="lax")
    return response


@app.post("/v1/auth/logout")
def auth_logout(_: ServiceAccess, response: Response, session: SessionToken = None):
    studio_auth.revoke(session)
    response.delete_cookie("studio_session",httponly=True,samesite="lax",
                           secure=bool(MODE=="production" or studio_auth.origin().startswith("https:")))
    return {"signed_out":True}


class RoleRequest(BaseModel):
    role: Literal["Admin","Editor","Author","Publisher","Reader"]


@app.get("/v1/auth/users")
def auth_users(user: SignedIn):
    require(user,"admin")
    if user.provider=="local" and not studio_auth.can_bootstrap():
        raise HTTPException(409, "Sign in as an administrator to manage users.")
    return studio_auth.list_users()


@app.put("/v1/auth/users/{user_id}/role")
def auth_assign_role(user_id: UUID, spec: RoleRequest, user: SignedIn):
    require(user,"admin")
    try:
        studio_auth.assign_role(str(user_id),spec.role,actor=user.id,bootstrap=user.provider=="local")
    except studio_auth.AuthError as exc:
        raise HTTPException(409,str(exc)) from exc
    return {"role":spec.role}


class ProviderRequest(BaseModel):
    config: registry.Definition
    client_secret: str = Field(default="", max_length=8192)
    clear_secret: bool = False


@app.get("/v1/admin/providers")
def admin_list_providers(user: SignedIn):
    require(user,"admin")
    return {"improvement_settings":article_improvement.settings(),"diagram_settings":section_diagrams.settings(),"providers":registry.list_definitions(),"flags":registry.active_flags(),
            "auth_origin":studio_auth.origin(),"publishing_origin":publishing_accounts._origin()}


@app.put("/v1/admin/providers/{purpose}/{slug}")
def admin_save_provider(purpose: Literal["auth","publish"], slug: str, spec: ProviderRequest,user: SignedIn):
    require(user,"admin")
    if spec.client_secret and spec.clear_secret:
        raise HTTPException(422,"Choose a replacement secret or clear the existing value.")
    if purpose=="auth" and studio_auth.effective_mode()=="sso" and user.provider==slug and (
        not spec.config.enabled or spec.clear_secret or not spec.config.client_id
    ):
        raise HTTPException(409,"Sign in as an Admin with another provider before disabling this one.")
    try:
        origin=studio_auth.origin() if purpose=="auth" else publishing_accounts._origin()
        registry.save(purpose,slug,spec.config,spec.client_secret,spec.clear_secret,user.id,origin)
    except (registry.RegistryError,publishing_accounts.ConnectionError) as exc:
        raise HTTPException(422,str(exc)) from exc
    return {"saved":True}


@app.put("/v1/admin/feature-flags")
def admin_set_flags(values: dict[str,bool],user: SignedIn):
    require(user,"admin")
    if "require_sso" in values:
        if values["require_sso"] and (user.provider=="local" or not studio_auth.provider_config(user.provider)):
            raise HTTPException(409,"Sign in as an SSO administrator before requiring sign-in.")
        if not values["require_sso"] and registry.flag("require_sso") and user.provider=="local":
            raise HTTPException(409,"Use an SSO administrator account to change the sign-in requirement.")
    try:
        return registry.set_flags(values,user.id)
    except registry.RegistryError as exc:
        raise HTTPException(422,str(exc)) from exc


@app.put("/v1/admin/diagram-settings")
def save_diagram_settings(spec: section_diagrams.DiagramSettings,user: SignedIn):
    require(user,"admin")
    section_diagrams.save_settings(spec,user.id)
    return spec


@app.put("/v1/admin/improvement-settings")
def save_improvement_settings(spec: article_improvement.ImprovementSettings,user: SignedIn):
    require(user,"admin")
    article_improvement.save_settings(spec,user.id)
    return spec


class JobSpec(BaseModel):
    diagram_format: Literal["auto","mermaid","drawio","none"] = "auto"
    topic: str = Field(min_length=3, max_length=240)
    domain: str
    profile: str = "STYLE_FOWLER"
    length: Literal[1000, 2500, 5000, 8000, 12000] = 1000
    source_urls: list[str] = Field(default_factory=list, max_length=6)
    channels: list[str] = Field(default_factory=lambda: ["LinkedIn Post"], max_length=10)
    engagement: Literal["Technical", "Educational", "Leadership", "Storytelling"] = "Technical"
    sample: str = Field(default="", max_length=10000)
    style_run: UUID | None = None
    series: bool = False
    writing: ArticlePreferences | None = None

    @field_validator("topic", mode="before")
    @classmethod
    def clean_topic(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def check_choices(self):
        if self.domain not in research.TOPICS or self.profile not in workflow.PROFILES:
            raise ValueError("Choose a supported domain and writing profile.")
        if self.profile == "STYLE_CUSTOM" and not self.style_run and len(self.sample.strip()) < 200:
            raise ValueError("A custom profile needs a sample of at least 200 characters.")
        if self.style_run and self.profile != "STYLE_CUSTOM":
            raise ValueError("Choose the custom profile to reuse a style sample.")
        if any(not research.allowed(url) for url in self.source_urls):
            raise ValueError("Reference URLs must use HTTPS on a supported source domain.")
        if any(channel not in workflow.SOCIAL for channel in self.channels):
            raise ValueError("Choose supported publishing formats.")
        self.channels = list(dict.fromkeys(self.channels))
        return self


class PublishSpec(BaseModel):
    job_id: UUID
    platform: str
    title: str = Field(min_length=3, max_length=240)
    body: str = Field(min_length=10, max_length=150000)
    schedule: datetime | None = None
    approved: bool = False
    account_id: UUID | None = None
    publish_now: bool = False

    @field_validator("platform")
    @classmethod
    def platform_supported(cls, platform):
        if platform not in publishing.PLATFORMS:
            raise ValueError("Choose a supported publishing platform.")
        return platform


class Engagement(BaseModel):
    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    clickthroughs: int | None = Field(default=None, ge=0)
    impressions: int | None = Field(default=None, ge=0)
    ctr: float | None = Field(default=None, ge=0, le=100)


class AccountRequest(BaseModel):
    credentials: dict[str, str] = Field(default_factory=dict, max_length=8)
    reauthorize: UUID | None = None

    @field_validator("credentials")
    @classmethod
    def credential_size(cls, values):
        if any(len(key) > 40 or len(value) > 8192 for key, value in values.items()):
            raise ValueError("One or more account fields are too long.")
        return values


class DeliveryRequest(BaseModel):
    account_id: UUID | None = None


class ScheduleRequest(DeliveryRequest):
    schedule: datetime
    approved: bool = False


class DraftCopy(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    body: str = Field(min_length=10, max_length=150000)


class RepurposeSpec(BaseModel):
    job_id: UUID
    platforms: list[str] = Field(min_length=1, max_length=11)

    @field_validator("platforms")
    @classmethod
    def unique_destinations(cls, values):
        if any(value not in publishing.PLATFORMS for value in values):
            raise ValueError("Choose supported publishing platforms.")
        return list(dict.fromkeys(values))

class IdeaQuery(BaseModel):
    mode: Literal["user", "ai", "hybrid"] = "ai"
    query: str = Field(default="", max_length=240)

    @model_validator(mode="after")
    def validate_query(self):
        self.query = self.query.strip()
        if self.mode in {"user", "hybrid"} and len(self.query) < 3:
            raise ValueError("Enter a topic with at least three characters.")
        if self.mode == "ai":
            self.query = ""
        return self


class IdeaSelection(BaseModel):
    idea_id: UUID


class SaveIdea(IdeaSelection):
    saved: bool = True


class ThoughtQuery(BaseModel):
    query: str = Field(default="", max_length=240)


def enqueue(task, local, *args):
    if redis:
        task.delay(*args)
    else:
        executor = publication_executor if task is worker.publish else local_executor
        executor.submit(local, *args)


def limit(tenant):
    if redis:
        with redis.pipeline() as pipeline:
            key = f"studio:rate:{tenant}:{int(time.time()) // 60}"
            count, _ = pipeline.incr(key).expire(key, 120).execute()
            if count > 8:
                raise HTTPException(429, "Too many generation requests. Try again in a minute.")


def queue_generation(tenant, job_id):
    try:
        enqueue(worker.generate, workflow.run_job, tenant, job_id)
    except Exception as exc:
        store.transition(tenant, job_id, "failed", expected="queued", error="Queue unavailable. Retry this run.")
        raise HTTPException(503, "Job queue unavailable.") from exc


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/v1/settings")
def settings(tenant: Tenant):
    return {"domains": list(research.TOPICS), "profiles": [{"id": key, "name": item[0], "structure": item[1]} for key, item in workflow.PROFILES.items()],
            "formats": workflow.SOCIAL, "model": workflow.MODEL, "queue": "celery" if redis else "local", "vector_search": bool(workflow.vectors.URL),
            "sources": sorted(research.HOSTS), "search_configured": bool(os.getenv("BRAVE_SEARCH_API_KEY")),
            "reference_uploads": {"extensions": references.EXTENSIONS, "max_files": references.MAX_FILES, "max_file_bytes": references.MAX_FILE_BYTES},
            "diagram_editing":section_diagrams.settings()["editing"],
            "diagram_editor": len(os.getenv("STUDIO_DIAGRAM_EDITOR_KEY", "")) >= 16,
            "publishers": {key: publishing.configured(key) for key in publishing.PLATFORMS},"feature_flags":registry.active_flags(),
            "writing_modes": list(MODES), "audiences": get_args(Audience), "author_profile": article_library.profile(tenant)}


@app.get("/v1/discover")
def discover(tenant: Tenant, domain: str, q: Annotated[str, Query(max_length=160)] = ""):
    if domain not in research.TOPICS:
        raise HTTPException(422, "Choose a supported research domain.")
    limit(tenant)
    results = research.search_authoritative(q, domain, recent=True)
    return {"recent": bool(results), "sources": results[:10] or [{"url": research.TOPICS[domain], "title": f"{domain} reference"}]}


def article_payload(spec, tenant):
    payload = spec.model_dump(mode="json")
    payload["diagram_settings"] = section_diagrams.settings()
    writing = spec.writing or ArticlePreferences()
    payload["writing"] = {**article_library.profile(tenant), **writing.model_dump(exclude_none=True)}
    payload["writing"]["world_class_mode"] = writing.world_class_mode or registry.flag("world_class_content")
    return payload


def submit_job(spec, tenant, documents=(), idea=None, thought=None):
    if spec.style_run:
        prior = store.get_job(tenant, str(spec.style_run))
        if (not prior or prior["stage"] != "ready" or article_library.status(tenant, str(spec.style_run)) == "deleted"
                or not (prior["result"] or {}).get("style_signature")):
            raise HTTPException(404, "Custom writing profile not found.")
    payload = article_payload(spec, tenant)
    payload["humanization_required"] = True
    if documents:
        payload["reference_documents"] = documents
    if idea:
        payload.update(idea_id=idea["id"], idea_category=idea["category"])
    if thought:
        payload.update(thought_leadership_id=thought["id"], thought_leadership_type=thought["insight_type"])
    job_id = store.create_job(tenant, payload)
    queue_generation(tenant, job_id)
    return {"id": job_id}


def dispatch_ideas(tenant, identifier):
    try:
        if redis:
            worker.discover_ideas.delay(tenant, identifier)
        else:
            idea_executor.submit(ideation_agent.run_discovery, tenant, identifier)
    except Exception as exc:
        ideation_agent.fail_dispatch(tenant, identifier)
        raise HTTPException(503, "Ideation queue unavailable.") from exc


@app.get("/api/ideas/categories")
def idea_categories(tenant: Tenant):
    return list(ideation_agent.CATEGORIES)


@app.get("/api/ideas/trending")
def idea_trending(tenant: Tenant):
    cards = [item for item in ideation_agent.list_cards(tenant) if item["trend_score"] and item["evidence"]]
    return sorted(cards, key=lambda item: item["trend_score"], reverse=True)[:40]


@app.get("/api/ideas/recommended")
def idea_recommended(tenant: Tenant, user: SignedIn):
    if "write" not in user.permissions:
        return {"groups":ideation_agent.recommendations(ideation_agent.list_cards(tenant)),"run":None}
    identifier, created = ideation_agent.start_run(tenant, "ai", "", daily=True)
    if created:
        dispatch_ideas(tenant, identifier)
    run = ideation_agent.get_run(tenant, identifier)
    result = run.pop("result") or {}
    cards = result.get("cards") or ideation_agent.list_cards(tenant)
    return {"groups": ideation_agent.recommendations(cards), "run": {**run, "result": {"sources": result["sources"]} if "sources" in result else None}}


@app.get("/api/ideas/radar")
def idea_radar(tenant: Tenant):
    cards = ideation_agent.list_cards(tenant)
    return {label: [item for item in cards if item["radar"] == label][:12] for label in ideation_agent.RADAR}


@app.get("/api/ideas/backlog")
def idea_backlog(tenant: Tenant, saved: bool = False):
    return ideation_agent.list_cards(tenant, saved=saved)


@app.get("/api/ideas/analytics")
def idea_analytics(tenant: Tenant):
    return ideation_agent.analytics(tenant)


@app.get("/api/ideas/runs/{identifier}")
def idea_run(identifier: UUID, tenant: Tenant):
    run = ideation_agent.get_run(tenant, str(identifier))
    if not run:
        raise HTTPException(404, "Ideation run not found.")
    return run


@app.post("/api/ideas/generate", status_code=202)
def idea_generate(spec: IdeaQuery, tenant: Tenant):
    limit(tenant)
    identifier, _ = ideation_agent.start_run(tenant, spec.mode, spec.query)
    dispatch_ideas(tenant, identifier)
    return {"id": identifier}


@app.post("/api/ideas/save")
def idea_save(spec: SaveIdea, tenant: Tenant):
    if not ideation_agent.save_card(tenant, str(spec.idea_id), spec.saved):
        raise HTTPException(404, "Idea not found.")
    return {"saved": spec.saved}


@app.post("/api/ideas/article", status_code=202)
def idea_article(spec: IdeaSelection, tenant: Tenant):
    limit(tenant)
    card = ideation_agent.get_card(tenant, str(spec.idea_id))
    if not card:
        raise HTTPException(404, "Idea not found.")
    urls = list(dict.fromkeys(item["url"] for item in card["evidence"] if research.allowed(item["url"])))[:5]
    if urls and research.TOPICS[card["domain"]] not in urls:
        urls.append(research.TOPICS[card["domain"]])
    article = JobSpec(topic=card["title"], domain=card["domain"], profile=card["recommended_style"],
                      length=card["recommended_length"], channels=card["recommended_platforms"], source_urls=urls)
    result = submit_job(article, tenant, idea=card)
    sync_idea(tenant, card["id"])
    return result


def sync_idea(tenant, idea_id):
    if not ideation_agent.vectors.URL:
        return
    try:
        if redis:
            worker.sync_idea.delay(tenant, idea_id)
        else:
            idea_executor.submit(ideation_agent.sync_selected, tenant, idea_id)
    except Exception:
        logger.exception("Could not enqueue Qdrant idea metrics update")


def dispatch_thought(tenant, identifier):
    try:
        if redis:
            worker.analyze_thought_leadership.delay(tenant, identifier)
        else:
            idea_executor.submit(thought_leadership_engine.run_batch, tenant, identifier)
    except Exception as exc:
        thought_leadership_engine.dispatch_failed(tenant, identifier)
        raise HTTPException(503, "Thought Leadership queue unavailable.") from exc


@app.get("/api/ideas/thought-leadership")
def thought_board(tenant: Tenant, user: SignedIn):
    revision = thought_leadership_engine.latest_seed_revision(tenant)
    current = thought_leadership_engine.get_batch(tenant)
    analyzed_at = current["created_at"].replace(tzinfo=current["created_at"].tzinfo or timezone.utc) if current else None
    if "write" in user.permissions and revision and (not current or (current["status"] in {"ready", "failed"} and revision > analyzed_at)):
        identifier, created = thought_leadership_engine.start_batch(tenant, revision=revision)
        if created:
            dispatch_thought(tenant, identifier)
        current = thought_leadership_engine.get_batch(tenant, identifier)
    return {"batch": current, "has_seeds": bool(revision)}


@app.post("/api/ideas/thought-leadership/generate", status_code=202)
def thought_generate(spec: ThoughtQuery, tenant: Tenant):
    limit(tenant)
    if not ideation_agent.list_cards(tenant):
        raise HTTPException(409, "Discover ideas before running Thought Leadership analysis.")
    identifier, _ = thought_leadership_engine.start_batch(tenant, spec.query.strip())
    dispatch_thought(tenant, identifier)
    return {"id": identifier}


@app.get("/api/ideas/thought-leadership/runs/{identifier}")
def thought_run(identifier: UUID, tenant: Tenant):
    run = thought_leadership_engine.get_batch(tenant, str(identifier))
    if not run:
        raise HTTPException(404, "Thought Leadership run not found.")
    return run


@app.post("/api/ideas/thought-leadership/article", status_code=202)
def thought_article(spec: IdeaSelection, tenant: Tenant):
    limit(tenant)
    card = thought_leadership_engine.get_card(tenant, str(spec.idea_id))
    if not card:
        raise HTTPException(404, "Thought Leadership idea not found.")
    urls = list(dict.fromkeys(item["url"] for item in card["supporting_signals"] if research.allowed(item["url"])))[:5]
    if urls and research.TOPICS[card["domain"]] not in urls:
        urls.append(research.TOPICS[card["domain"]])
    seed = ideation_agent.get_card(tenant, card["seed_id"])
    job_spec = JobSpec(topic=card["title"], domain=card["domain"], profile=card["recommended_style"],
                       length=seed["recommended_length"] if seed else 1000,
                       channels=seed["recommended_platforms"] if seed else ["LinkedIn Post"], source_urls=urls)
    result = submit_job(job_spec, tenant, idea=seed, thought=card)
    sync_thought(tenant, card["id"])
    return result


def sync_thought(tenant, identifier):
    if not thought_leadership_engine.vectors.URL:
        return
    try:
        if redis:
            worker.sync_thought_leadership.delay(tenant, identifier)
        else:
            idea_executor.submit(thought_leadership_engine.sync_card, tenant, identifier)
    except Exception:
        logger.exception("Could not enqueue Thought Leadership metrics update")


@app.post("/v1/jobs", status_code=202)
def create_job(spec: JobSpec, tenant: Tenant):
    limit(tenant)
    return submit_job(spec, tenant)


@app.post("/v1/jobs/with-references", status_code=202)
def create_job_with_references(tenant: Tenant, spec: Annotated[str, Form(max_length=24000)],
                               files: Annotated[list[UploadFile], File(min_length=1, max_length=references.MAX_FILES)]):
    limit(tenant)
    try:
        job_spec = JobSpec.model_validate_json(spec)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False, include_input=False)) from exc
    documents = []
    for file in files:
        filename = file.filename or "Reference"
        if file.size is not None and file.size > references.MAX_FILE_BYTES:
            raise HTTPException(413, f"{filename[:200]} exceeds the 5 MB per-file limit.")
        content = file.file.read(references.MAX_FILE_BYTES + 1)
        if len(content) > references.MAX_FILE_BYTES:
            raise HTTPException(413, f"{filename[:200]} exceeds the 5 MB per-file limit.")
        try:
            documents.append(references.extract_reference(filename, content))
        except references.ReferenceError as exc:
            raise HTTPException(422, f"{filename[:200]}: {exc}") from exc
    return submit_job(job_spec, tenant, documents)


def public_job(job):
    job["input"].pop("reference_documents", None)
    if job.get("result"):
        job["result"] = {key: value for key, value in job["result"].items() if key != "reader_improvement"}
        job["result"] = diagram_rendering.public_result(job["tenant"], job["id"], job["result"])
        result = job["result"]
        if "diagram_report" in result:
            result["diagram_report"] = section_diagrams.inspect_revision(result,job["tenant"],job["id"])
        if "article" in result and "review" in result and "reader_experience" not in result["review"]:
            result["review"] = {**result["review"], "reader_experience": reader_experience.ReaderExperienceReviewer.review(
                result["article"], result["review"].get("scores", {}), result.get("media_assets", []), result.get("diagrams", []))}
    return job


@app.get("/v1/jobs")
def jobs(tenant: Tenant, view: Literal["active", "archived", "deleted", "all"] = "active",
         limit: Annotated[int, Query(ge=1, le=100)] = 100, offset: Annotated[int, Query(ge=0)] = 0):
    return [public_job(job) for job in article_library.list_articles(tenant, view, limit, offset)]


@app.put("/v1/author-profile")
def update_author_profile(spec: AuthorProfile, tenant: Tenant):
    return article_library.save_profile(tenant, spec.model_dump())


@app.post("/v1/jobs/draft", status_code=201)
def new_draft(spec: JobSpec, tenant: Tenant):
    return {"id": article_library.create_draft(tenant, article_payload(spec, tenant))}


class ArticleUpdate(BaseModel):
    title: str = Field(min_length=3, max_length=240, pattern=r"^[^\r\n]+$")
    body: str = Field(max_length=170000)
    revision: int = Field(ge=0)


class ArticleAction(BaseModel):
    action: Literal["archive", "trash", "restore", "purge", "clone"]
    confirmed: bool = False


@app.put("/v1/jobs/{job_id}/article")
def edit_article(job_id: UUID, spec: ArticleUpdate, tenant: Tenant):
    try:
        saved = article_library.edit(tenant, str(job_id), spec.title, spec.body, spec.revision)
    except article_library.LibraryError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not saved:
        raise HTTPException(404, "Article not found.")
    return {"saved": True}


class ImproveArticle(BaseModel):
    revision: int = Field(ge=0)
    options: list[str] = Field(default_factory=list, max_length=len(reader_experience.IMPROVEMENTS))
    instruction: str = Field(default="", max_length=1500)
    target: str = Field(default="article", pattern=r"^(article|(?:section|paragraph):\d{1,6})$")
    mode: article_improvement.Mode | None = None
    resume: UUID | None = None
    regenerate: list[str] = Field(default_factory=list, max_length=100)


def editable_article(tenant, identifier):
    item = store.get_job(tenant, identifier)
    if not item or not (item["result"] or {}).get("article") or article_library.status(tenant, identifier) == "deleted":
        raise HTTPException(404, "Article not found.")
    return item


@app.get("/v1/jobs/{job_id}/lab")
def download_lab(job_id: UUID, user: SignedIn):
    import practical_labs
    tenant = require(user, "read")
    item = editable_article(tenant, str(job_id))
    try:
        content = practical_labs.archive(item["result"]["article"])
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(content, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="practical-lab.zip"',
                             "Cache-Control": "no-store"})


@app.get("/v1/jobs/{job_id}/copilot-targets")
def copilot_targets(job_id: UUID, user: SignedIn):
    from agents.article_copilot import targets

    identifier = str(job_id)
    item = editable_article(require(user, "write"), identifier)
    result = item["result"]
    _, _, options = targets(result["article"])
    return {"revision": result.get("revision", 0), **options}


@app.get("/v1/jobs/{job_id}/outline")
def article_outline(job_id: UUID, user: SignedIn):
    from agents.document_editor import outline_view

    item = editable_article(require(user, "write"), str(job_id))
    return {"revision": item["result"].get("revision", 0), "sections": outline_view(item["result"]["article"])}


class ReorderOutline(BaseModel):
    revision: int = Field(ge=0)
    order: list[Annotated[str, Field(pattern=r"^section:\d{1,6}$")]] = Field(min_length=1, max_length=250)


@app.put("/v1/jobs/{job_id}/outline")
def reorder_outline(job_id: UUID, spec: ReorderOutline, user: SignedIn):
    try:
        saved = article_library.edit(require(user, "write"), str(job_id), None, None, spec.revision, outline_order=spec.order)
    except article_library.LibraryError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not saved:
        raise HTTPException(404, "Article not found.")
    return {"saved": True, "revision": spec.revision+1}


@app.get("/v1/jobs/{job_id}/audit")
def article_audit(job_id: UUID, user: SignedIn, offset: int = Query(0, ge=0)):
    tenant, identifier = require(user, "write"), str(job_id)
    editable_article(tenant, identifier)
    from sqlalchemy import select

    with store.engine.connect() as connection:
        rows = connection.execute(select(store.audit.c.event, store.audit.c.created_at).where(
            store.article_scope(store.audit, tenant, identifier)).order_by(store.audit.c.created_at.desc(), store.audit.c.id)
            .offset(offset).limit(51)).mappings().all()
    return {"events": [dict(row) for row in rows[:50]], "has_more": len(rows) > 50}


@app.get("/v1/jobs/{job_id}/versions")
def list_article_versions(job_id: UUID, user: SignedIn, offset: int = Query(0, ge=0)):
    tenant, identifier = require(user, "write"), str(job_id)
    item = editable_article(tenant, identifier)
    records = article_library.list_versions(tenant, identifier, item, offset, 26)
    return {"versions": records[:25], "has_more": len(records) > 25, "current": item["result"].get("revision", 0)}


@app.get("/v1/jobs/{job_id}/versions/{number}")
def article_version(job_id: UUID, number: int, user: SignedIn, compare_to: int | None = Query(None, ge=0)):
    tenant, identifier = require(user, "write"), str(job_id)
    item = editable_article(tenant, identifier)
    saved = article_library.version(tenant, identifier, item, number)
    if saved is None:
        raise HTTPException(404, "Article version not found.")
    saved["article"] = diagram_rendering.clean_markdown(saved["article"])
    if compare_to is not None:
        baseline = article_library.version(tenant, identifier, item, compare_to)
        if baseline is None:
            raise HTTPException(404, "Comparison version not found.")
        saved["changes"] = article_library.compare_versions(diagram_rendering.clean_markdown(baseline["article"]), saved["article"])
    return saved


class RestoreVersion(BaseModel):
    revision: int = Field(ge=0)


@app.put("/v1/jobs/{job_id}/versions/{number}")
def restore_article_version(job_id: UUID, number: int, spec: RestoreVersion, user: SignedIn):
    tenant, identifier = require(user, "write"), str(job_id)
    try:
        saved = article_library.edit(tenant, identifier, None, None, spec.revision, restore=number)
    except article_library.LibraryError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not saved:
        raise HTTPException(404, "Article not found.")
    return {"saved": True, "revision": spec.revision+1}


@app.post("/v1/jobs/{job_id}/improve", status_code=202)
def start_improvement(job_id: UUID, spec: ImproveArticle, tenant: Tenant):
    identifier, attempt = str(job_id), str(uuid4())
    instruction = spec.instruction.strip()
    if instruction and spec.options:
        raise HTTPException(422, "Choose either a Copilot instruction or preset improvements.")
    if not instruction and (spec.target != "article" or set(spec.options) - reader_experience.IMPROVEMENTS.keys()):
        raise HTTPException(422, "Choose supported article improvements.")
    limit(tenant)
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            raise HTTPException(404, "Article not found.")
        result = item["result"] or {}
        state = store.article_state(connection, tenant, identifier)
        if item["stage"] != "ready" or not result.get("article") or state in {"deleted", "archived"}:
            raise HTTPException(409, "Choose an active, completed article.")
        if result.get("revision", 0) != spec.revision:
            raise HTTPException(409, "The article changed. Reload it before requesting improvements.")
        previous = result.get("reader_improvement") or {}
        started = store.now().timestamp()
        if previous.get("status") == "running" and started - previous["started"] < 1800:
            raise HTTPException(409, "An improvement is already running.")
        proposal = {"status": "running", "attempt": attempt, "revision": spec.revision, "started": started,
                    "settings":article_improvement.settings(),"options":list(dict.fromkeys(spec.options)),
                    "progress": {"step": "Waiting in queue", "percentage": 0, "eta_seconds": None}}
        proposal["mode"] = spec.mode or (None if instruction else
            ("visual" if set(spec.options)<={"visuals","visual_flow"} else "deep" if set(spec.options)&{"stories","examples","analogies","engagement","humor"} else "quick")
            if spec.options else proposal["settings"]["default_mode"])
        if spec.resume:
            if previous.get("attempt")!=str(spec.resume) or previous.get("revision")!=spec.revision or previous.get("status") not in {"failed","ready","no_changes","running"}:
                raise HTTPException(409,"Choose the current stopped preview to resume.")
            if set(spec.regenerate)-{c["id"] for c in previous.get("changes",[])}:
                raise HTTPException(422,"Choose current preview changes to regenerate.")
            proposal.update({k:previous[k] for k in ("mode","settings","options","instruction","target","target_label") if k in previous})
            proposal["checkpoints"] = {k:v for k,v in previous.get("checkpoints",{}).items() if k not in spec.regenerate and "article" not in spec.regenerate}
        if instruction:
            from agents.article_copilot import targets
            from agents.document_editor import is_structure_request

            available, _, choices = targets(result["article"])
            if not available.get(spec.target) and not (spec.target == "article" and is_structure_request(instruction)):
                raise HTTPException(422, "Choose a target with editable prose in this revision.")
            target_label = next((choice["label"] for choice in (*choices["sections"], *choices["paragraphs"])
                                 if choice["id"] == spec.target), "Whole article")
            proposal.update(instruction=instruction, target=spec.target, target_label=target_label)
        connection.execute(update(store.jobs).where(store.jobs.c.id == identifier, store.jobs.c.tenant == tenant)
                           .values(result={**result, "reader_improvement": proposal}))
    try:
        enqueue(worker.improve_article, workflow.improve_revision, tenant, identifier, spec.revision, attempt,
                proposal["options"])
    except Exception as exc:
        workflow.save_improvement(tenant, identifier, spec.revision, attempt, {"status": "failed"})
        raise HTTPException(503, "Article improvement queue unavailable.") from exc
    return {key: value for key, value in proposal.items() if key not in {"started","checkpoints"}}


@app.get("/v1/jobs/{job_id}/improve")
def get_improvement(job_id: UUID, user: SignedIn):
    tenant = require(user, "write")
    identifier = str(job_id)
    item = store.get_job(tenant, identifier)
    if not item or article_library.status(tenant, identifier) in {"archived", "deleted"}:
        raise HTTPException(404, "Article not found.")
    proposal = (item["result"] or {}).get("reader_improvement") or {"status": "idle"}
    response = {key: value for key, value in proposal.items() if key != "started"}
    response["default_mode"] = article_improvement.settings()["default_mode"]
    response.pop("checkpoints",None)
    if proposal.get("status")=="running" and proposal.get("started"):
        response["progress"] = {**response.get("progress",{}),"elapsed_seconds":max(0,int(store.now().timestamp()-proposal["started"]))}
    if isinstance(response.get("article"), str):
        response["article"] = diagram_rendering.clean_markdown(response["article"])
    if isinstance(response.get("original_article"),str):
        response["original_article"] = diagram_rendering.clean_markdown(response["original_article"])
    if response.get("changes"):
        response["changes"] = [{**c,"before":diagram_rendering.clean_markdown(c["before"]),"after":diagram_rendering.clean_markdown(c["after"]),
            "diff":[{**d,"before":diagram_rendering.clean_markdown(d["before"]),"after":diagram_rendering.clean_markdown(d["after"])} for d in c["diff"]]}
            for c in response["changes"]]
    return response


class ApplyImprovement(BaseModel):
    revision: int = Field(ge=0)
    attempt: UUID
    selected: list[str] | None = Field(default=None, max_length=100)
    reject: bool = False


@app.put("/v1/jobs/{job_id}/improve")
def apply_improvement(job_id: UUID, spec: ApplyImprovement, tenant: Tenant):
    if spec.reject:
        with store.engine.begin() as connection:
            item = store.lock_article(connection,tenant,str(job_id))
            result = item["result"] if item else {}
            pending = (result or {}).get("reader_improvement",{})
            if pending.get("attempt")!=str(spec.attempt) or (result or {}).get("revision",0)!=spec.revision:
                raise HTTPException(409,"The preview changed. Reload before rejecting it.")
            connection.execute(update(store.jobs).where(store.jobs.c.tenant==tenant,store.jobs.c.id==str(job_id)).values(
                result={**result,"reader_improvement":{**pending,"status":"rejected"}}))
            store.record(connection,tenant,str(job_id),"improvement_rejected")
        return {"saved":False,"rejected":True}
    try:
        saved = article_library.edit(tenant, str(job_id), None, None, spec.revision, improvement=str(spec.attempt),selected_changes=spec.selected)
    except article_library.LibraryError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not saved:
        raise HTTPException(404, "Article not found.")
    return {"saved": True}


@app.post("/v1/jobs/{job_id}/lifecycle")
def change_article(job_id: UUID, spec: ArticleAction, tenant: Tenant):
    identifier = str(job_id)
    try:
        if spec.action == "clone":
            identifier = article_library.clone(tenant, identifier)
            saved = bool(identifier)
        else:
            saved = article_library.change_state(tenant, identifier, spec.action, spec.confirmed)
    except article_library.LibraryError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not saved:
        raise HTTPException(404, "Article not found.")
    return {"id": identifier}


@app.post("/v1/jobs/{job_id}/quality-check", status_code=202)
def review_article_revision(job_id: UUID, tenant: Tenant):
    identifier, attempt = str(job_id), str(uuid4())
    limit(tenant)
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            raise HTTPException(404, "Article not found.")
        result = item["result"] or {}
        if not result or store.article_state(connection, tenant, identifier) in {"deleted", "archived"}:
            raise HTTPException(409, "Choose an active, completed article.")
        revision = result.get("revision", 0)
        started = store.now().timestamp()
        if result.get("review_status") == "running" and started - result.get("review_started", 0) < 1800:
            raise HTTPException(409, "A quality check is already running.")
        connection.execute(update(store.jobs).where(store.jobs.c.id == identifier, store.jobs.c.tenant == tenant)
                           .values(result={**result, "review_status": "running", "review_attempt": attempt, "review_started": started}))
    try:
        enqueue(worker.check_quality, workflow.review_revision, tenant, identifier, revision, attempt)
    except Exception as exc:
        with store.engine.begin() as connection:
            item = store.lock_article(connection, tenant, identifier)
            if item and item["result"].get("review_attempt") == attempt:
                connection.execute(update(store.jobs).where(store.jobs.c.id == identifier, store.jobs.c.tenant == tenant)
                                   .values(result={**item["result"], "review_status": "failed"}))
        raise HTTPException(503, "Quality review queue unavailable.") from exc
    return {"status": "running"}


class ReadingMetrics(BaseModel):
    viewer: UUID
    revision: int = Field(ge=0)
    seconds: int = Field(ge=0, le=36000)
    depth: int = Field(ge=0, le=100)
    clicks: int = Field(ge=0, le=500)
    shares: int = Field(ge=0, le=500)
    liked: bool = False
    bookmarked: bool = False


@app.put("/v1/jobs/{job_id}/reading")
def reading_metrics(job_id: UUID, sample: ReadingMetrics, tenant: Tenant):
    if not reader_engagement.record(tenant, str(job_id), str(sample.viewer), sample.revision,
                                     sample.model_dump(exclude={"viewer", "revision"})):
        raise HTTPException(404, "Article revision not available.")
    return {"saved": True}


@app.get("/v1/reading-analytics")
def reading_analytics(tenant: Tenant):
    return reader_engagement.insights(tenant)


@app.get("/v1/knowledge")
def knowledge(tenant: Tenant, q: Annotated[str, Query(max_length=240)] = "", domain: str = ""):
    if domain and domain not in research.TOPICS:
        raise HTTPException(422, "Choose a supported knowledge domain.")
    if q.strip() and domain and workflow.vectors.URL:
        try:
            return workflow.vectors.index_and_search(tenant, domain, q.strip(), [])
        except Exception as exc:
            logger.exception("Knowledge search failed")
            raise HTTPException(503, "Vector search is unavailable.") from exc
    return store.knowledge_sources(tenant, q, domain)


@app.get("/v1/styles")
def styles(tenant: Tenant):
    return store.custom_styles(tenant)


@app.get("/v1/jobs/{job_id}")
def job(job_id: UUID, tenant: Tenant):
    result = store.get_job(tenant, str(job_id))
    if result is None:
        raise HTTPException(404, "Run not found.")
    status = article_library.status(tenant, str(job_id))
    if status == "deleted":
        raise HTTPException(404, "Article is in the Recycle Bin.")
    public = {**public_job(result), "article_status": status}
    if public["stage"] == "ready" and public.get("result"):
        public["result"]["publication_copy"] = publishing.prepare_copy(public["result"], public["input"])
    manager = ArticleStateManager(tenant, str(job_id))
    if review := manager.get("editorial_review"):
        public["editorial_review"] = review
    if progress := manager.progress(result["stage"]):
        public["progress"] = progress
    return public


class EditorialDecision(BaseModel):
    status: Literal["approved","changes_requested"]
    note: str = Field(default="", max_length=1500)
    revision: int | None = Field(default=None, ge=0)


@app.put("/v1/jobs/{job_id}/editorial-review")
def save_editorial_review(job_id: UUID, spec: EditorialDecision, user: SignedIn):
    tenant = require(user,"review")
    identifier = str(job_id)
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            raise HTTPException(404, "Run not found.")
        if item["stage"] != "ready" or store.article_state(connection, tenant, identifier) in {"archived", "deleted"}:
            raise HTTPException(409, "Choose an active, completed article.")
        if spec.revision is not None and (item["result"] or {}).get("revision", 0) != spec.revision:
            raise HTTPException(409, "The article changed. Reload it before recording an editorial decision.")
        result = item["result"] or {}
        if spec.status=="approved" and section_diagrams.missing(result,item["input"].get("diagram_settings",{}),tenant,identifier):
            raise HTTPException(409,"Resolve missing section diagrams before approval.")
        storytelling = result.get("review", {}).get("storytelling_review")
        if (spec.status == "approved" and storytelling is not None
                and (not storytelling["passed"] or storytelling["revision"] != result.get("revision", 0))):
            raise HTTPException(409, "Pass the Indian storytelling quality check before approving.")
        if spec.status == "approved" and (item["input"].get("writing") or {}).get("world_class_mode") and not (
            (item["result"]["review"].get("quality_gate") or {}).get("passed")
        ):
            raise HTTPException(409, "Pass the World Class quality check before approving.")
        if spec.status == "changes_requested" and article_library._pending_delivery(connection, tenant, identifier):
            raise HTTPException(409, "Cancel scheduled deliveries or wait for active delivery first.")
        decision = {**spec.model_dump(exclude_none=True), "reviewed_at": store.now().isoformat()}
        keys = dict(tenant=tenant, article_id=identifier, name="editorial_review")
        values = dict(payload=decision, updated_at=store.now())
        scope = [checkpoints.c[key] == value for key, value in keys.items()]
        if not connection.execute(update(checkpoints).where(*scope).values(**values)).rowcount:
            connection.execute(insert(checkpoints).values(**keys, **values))
        return decision


def diagram_image(row, image_format, cache):
    if not row:
        raise HTTPException(404, "Diagram temporarily unavailable")
    return Response(row[image_format], media_type="image/svg+xml" if image_format == "svg" else "image/png",
                    headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "default-src 'none'; sandbox"})


class DiagramPreview(BaseModel):
    revision: int = Field(ge=0)
    format: Literal["auto","mermaid","drawio"] = "auto"
    target: UUID | None = None
    base: UUID | None = None
    section: str = Field(default="article",max_length=80)
    action: Literal["generate","layout","convert","edit"] = "generate"
    source: str | None = Field(default=None,max_length=64000)
    instruction: str = Field(default="",max_length=2000)


@app.post("/v1/jobs/{job_id}/diagram-preview")
def preview_diagram(job_id: UUID, spec: DiagramPreview, user: SignedIn):
    tenant = require(user,"review")
    if not section_diagrams.settings()["editing"]:
        raise HTTPException(403,"Manual diagram editing is disabled.")
    identifier = str(job_id)
    item = store.get_job(tenant,identifier)
    if not item or not item.get("result") or article_library.status(tenant,identifier) in {"archived","deleted"}:
        raise HTTPException(404,"Article unavailable.")
    if item["result"].get("revision",0) != spec.revision:
        raise HTTPException(409,"Reload the current article revision.")
    try:
        return diagram_studio.preview(tenant,identifier,item,fmt=spec.format,target=str(spec.target) if spec.target else None,
                                      base=str(spec.base) if spec.base else None,section=spec.section,action=spec.action,
                                      source=spec.source,instruction=spec.instruction)
    except workflow.Resumable as exc:
        raise HTTPException(503,"Diagram generation is temporarily unavailable. Retry when the model is ready.") from exc
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@app.get("/v1/diagrams/{diagram_id}/source")
def diagram_source(diagram_id: UUID, tenant: Tenant,
                   editor_key: Annotated[str | None, Header(alias="X-Studio-Editor-Key")] = None):
    expected = os.getenv("STUDIO_DIAGRAM_EDITOR_KEY", "")
    if len(expected) < 16 or not editor_key or not compare_digest(editor_key.encode(), expected.encode()):
        raise HTTPException(403, "Editor access required.")
    row = diagram_rendering.lookup(str(diagram_id), tenant)
    if not row or not store.get_job(tenant, row["job_id"]) or article_library.status(tenant, row["job_id"]) == "deleted":
        raise HTTPException(404, "Diagram temporarily unavailable")
    editable = diagram_rendering._legacy_graph(row["source"]) or {}
    return Response(editable.get("diagram_source", row["source"]), media_type="text/plain", headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/v1/diagrams/{diagram_id}/{image_format}")
def private_diagram(diagram_id: UUID, image_format: Literal["svg", "png"], tenant: Tenant):
    row = diagram_rendering.lookup(str(diagram_id), tenant)
    if row and (not store.get_job(tenant, row["job_id"]) or article_library.status(tenant, row["job_id"]) == "deleted"):
        row = None
    return diagram_image(row, image_format, "private, max-age=3600")


@app.get("/public/diagrams/{diagram_id}.png")
def public_diagram(diagram_id: UUID):
    return diagram_image(diagram_rendering.lookup(str(diagram_id)), "png", "public, max-age=3600")


def visual_image(row, variant, cache, download=False):
    if row is None:
        raise HTTPException(404, "Image unavailable.")
    extension = "svg" if variant == "svg" else "png"
    headers = {"Cache-Control": cache, "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{row["asset_type"]}-{row["id"]}.{extension}"'
    return Response(row[variant], media_type="image/svg+xml" if extension == "svg" else "image/png", headers=headers)


@app.get("/v1/media/search")
def find_visuals(tenant: Tenant, q: Annotated[str, Query(min_length=2, max_length=240)], asset_type: str | None = None):
    try:
        results = visual_content_agent.search(tenant, q, asset_type)
        return [item for item in results if store.get_job(tenant, item["article_id"])
                and article_library.status(tenant, item["article_id"]) != "deleted"]
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Visual search is unavailable.") from exc


@app.get("/v1/media/{identifier}/{variant}")
def private_visual(identifier: UUID, variant: Literal["svg", "png", "thumbnail"], tenant: Tenant, download: bool = False):
    row = visual_content_agent.lookup(str(identifier), tenant)
    if row and (not store.get_job(tenant, row["article_id"]) or article_library.status(tenant, row["article_id"]) == "deleted"):
        row = None
    return visual_image(row, variant, "private, max-age=3600", download)


@app.get("/public/media/{identifier}.png")
def public_visual(identifier: UUID):
    return visual_image(visual_content_agent.lookup(str(identifier), public=True), "png", "public, max-age=3600")


@app.post("/v1/jobs/{job_id}/retry", status_code=202)
@app.post("/v1/jobs/{job_id}/resume", status_code=202)
def retry(job_id: UUID, tenant: Tenant):
    limit(tenant)
    identifier = str(job_id)
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            raise HTTPException(404, "Run not found.")
        if item["stage"] not in {"failed", "resumable"} or store.article_state(connection, tenant, identifier) in {"deleted", "archived"}:
            raise HTTPException(409, "Only active paused or failed runs can be resumed.")
        connection.execute(update(store.jobs).where(store.jobs.c.id == identifier, store.jobs.c.tenant == tenant)
                           .values(stage="queued", error=None))
        store.record(connection, tenant, identifier, "queued")
    queue_generation(tenant, identifier)
    return {"id": identifier}


@app.get("/v1/publications")
def publications(tenant: Tenant):
    return publishing.list_publications(tenant)


@app.post("/v1/publications/repurpose")
def repurpose_publication(spec: RepurposeSpec, tenant: Tenant):
    job_id = str(spec.job_id)
    job = store.get_job(tenant, job_id)
    if not job or job["stage"] != "ready":
        raise HTTPException(409, "Choose a completed editorial run.")
    job = public_job(job)
    prepared = publishing.prepare_copy(job["result"] or {}, job["input"])
    if not prepared:
        raise HTTPException(409, "This run has no article to repurpose.")
    created, existing = [], []
    for platform in spec.platforms:
        copy = prepared[platform]
        try:
            publishing.create(tenant, job_id, platform, copy["title"], copy["body"], None)
        except IntegrityError:
            existing.append(platform)
        except publishing_accounts.ConnectionError as exc:
            raise HTTPException(409, str(exc)) from exc
        else:
            created.append(platform)
    return {"created":created,"existing":existing}

@app.get("/v1/connections")
def connection_list(tenant: Tenant):
    return publishing_accounts.list_connections(tenant)


def provider_exists(provider):
    if provider not in publishing_accounts.PROVIDERS:
        raise HTTPException(404, "Publishing platform not found.")


@app.post("/v1/connections/{provider}/connect", status_code=201)
def connect_account(provider: str, spec: AccountRequest, tenant: Tenant):
    provider_exists(provider)
    limit(tenant)
    try:
        identifier = publishing_accounts.connect(tenant, provider, spec.credentials, str(spec.reauthorize) if spec.reauthorize else None)
    except (publishing_accounts.ConnectionError,registry.RegistryError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(422, "The platform could not verify these credentials.") from exc
    return {"id":identifier}


@app.post("/v1/connections/{provider}/authorize")
def authorize_account(provider: str, spec: AccountRequest, tenant: Tenant,
                      browser: Annotated[str, Header(alias="X-Studio-OAuth-Browser")] = ""):
    provider_exists(provider)
    limit(tenant)
    try:
        url = publishing_accounts.begin(tenant, provider, browser, spec.credentials, str(spec.reauthorize) if spec.reauthorize else None)
    except (publishing_accounts.ConnectionError,registry.RegistryError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"authorization_url":url}


@app.get("/v1/connections/{provider}/callback")
def account_callback(provider: str, tenant: Tenant,
                     browser: Annotated[str, Header(alias="X-Studio-OAuth-Browser")] = "",
                     state: str = "", code: str = ""):
    provider_exists(provider)
    try:
        publishing_accounts.finish(tenant, provider, state, browser, code)
        outcome = "connected"
    except (httpx.HTTPError, KeyError, ValueError):
        outcome = "connection-failed"
    return RedirectResponse(f"/?publishing={outcome}", status_code=303, headers={"Cache-Control":"no-store"})


@app.post("/v1/connections/{identifier}/disconnect")
def disconnect_account(identifier: UUID, tenant: Tenant):
    if not publishing_accounts.disconnect(tenant, str(identifier)):
        raise HTTPException(404, "Publishing account not found.")
    return {"disconnected":True}


def verify_destination(tenant, platform, account_id):
    if not registry.flag("direct_publishing") or not registry.policy(publishing_accounts.SLUG_BY_NAME[platform],"publish"):
        raise HTTPException(409,"Publishing is disabled for this platform.")
    if account_id:
        account = publishing_accounts.get(tenant, account_id, platform)
        if not account or account["status"] != "connected":
            raise HTTPException(409, "Reconnect the account selected for this publication.")
    elif tenant!=TENANT or not publishing.configured(platform):
        raise HTTPException(409, "Choose a connected publishing account.")


def queue_publication(tenant, identifier, account_id=None):
    try:
        if not publishing.claim_for_delivery(tenant, identifier, account_id):
            raise HTTPException(409, "Only draft or explicitly rejected publications can be sent.")
    except publishing_accounts.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from exc
    try:
        enqueue(worker.publish, publishing.send, tenant, identifier)
    except Exception as exc:
        publishing.update_status(tenant, identifier, ["queued"], "failed", error="Queue unavailable.")
        raise HTTPException(503, "Publishing queue unavailable.") from exc


@app.post("/v1/publications", status_code=201)
def create_publication(spec: PublishSpec, tenant: Tenant, user: SignedIn):
    item = store.get_job(tenant, str(spec.job_id))
    if not item or item["stage"] != "ready":
        raise HTTPException(409, "Choose a completed editorial run.")
    if spec.schedule and (spec.schedule.utcoffset() is None or spec.schedule <= store.now()):
        raise HTTPException(422, "Schedule a future time with a time zone.")
    if spec.schedule and spec.publish_now:
        raise HTTPException(422, "Choose a schedule or publish now.")
    account_id = str(spec.account_id) if spec.account_id else None
    if spec.schedule and not registry.flag("scheduling"):
        raise HTTPException(409,"Scheduling is disabled.")
    if account_id or spec.schedule or spec.publish_now:
        require(user,"publish")
    if account_id or spec.schedule or spec.publish_now:
        verify_destination(tenant, spec.platform, account_id)
    if spec.schedule or spec.publish_now:
        if not spec.approved:
            raise HTTPException(409, "Approve this publication before sending it.")
        try:
            publishing.validate_copy(spec.platform, spec.body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    try:
        publication_id = publishing.create(tenant, str(spec.job_id), spec.platform, spec.title, spec.body, spec.schedule,
                                           account_id, publish_now=spec.publish_now)
    except IntegrityError as exc:
        raise HTTPException(409, "A publication for this run and platform already exists.") from exc
    except publishing_accounts.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from exc
    if spec.publish_now:
        queue_publication(tenant, publication_id)
    return {"id": publication_id}


@app.post("/v1/publications/{publication_id}/publish", status_code=202)
def publish(publication_id: UUID, tenant: Tenant, spec: DeliveryRequest | None = None):
    identifier = str(publication_id)
    row = publishing.get_publication(tenant, identifier)
    if not row:
        raise HTTPException(404, "Publication not found.")
    bound = publishing.selected_account(tenant, identifier)
    account_id = str(spec.account_id) if spec and spec.account_id else bound
    verify_destination(tenant, row["platform"], account_id)
    try:
        publishing.validate_copy(row["platform"], row["snapshot"]["body"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    queue_publication(tenant, identifier, account_id)
    return {"id": identifier}


@app.post("/v1/publications/{publication_id}/schedule")
def schedule_publication(publication_id: UUID, spec: ScheduleRequest, tenant: Tenant):
    if not registry.flag("scheduling"):
        raise HTTPException(409,"Scheduling is disabled.")
    if spec.schedule.utcoffset() is None or spec.schedule <= store.now():
        raise HTTPException(422, "Schedule a future time with a time zone.")
    if not spec.approved:
        raise HTTPException(409, "Approve this publication before scheduling it.")
    identifier = str(publication_id)
    row = publishing.get_publication(tenant, identifier)
    if not row:
        raise HTTPException(404, "Publication not found.")
    bound = publishing.selected_account(tenant, identifier)
    account_id = str(spec.account_id) if spec.account_id else bound
    verify_destination(tenant, row["platform"], account_id)
    try:
        publishing.validate_copy(row["platform"], row["snapshot"]["body"])
        changed = publishing.claim_for_delivery(tenant, identifier, account_id, spec.schedule)
    except publishing_accounts.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not changed:
        raise HTTPException(409, "Only a draft or explicitly rejected publication can be scheduled.")
    return {"id":identifier,"status":"scheduled"}

@app.get("/v1/publications/{publication_id}/draft")
def publication_draft(publication_id: UUID, tenant: Tenant):
    row = publishing.get_publication(tenant, str(publication_id))
    if not row:
        raise HTTPException(404, "Publication not found.")
    return row["snapshot"]


@app.put("/v1/publications/{publication_id}/draft")
def update_publication_draft(publication_id: UUID, spec: DraftCopy, tenant: Tenant):
    if not publishing.update_status(tenant, str(publication_id), ["draft","failed","stale"], "draft",
                                    snapshot=spec.model_dump(), due_at=None, error=None):
        raise HTTPException(409, "Only an editable draft can be changed.")
    return {"saved":True}

@app.post("/v1/publications/{publication_id}/unschedule")
def unschedule(publication_id: UUID, tenant: Tenant):
    if not publishing.update_status(tenant, str(publication_id), ["scheduled"], "draft", due_at=None):
        raise HTTPException(409, "Only pending schedules can be cancelled.")
    return {"status": "draft"}


@app.put("/v1/publications/{publication_id}/feedback")
def feedback(publication_id: UUID, counts: Engagement, tenant: Tenant):
    if not registry.flag("platform_analytics"):
        raise HTTPException(409,"Platform analytics are disabled.")
    metrics = counts.model_dump(exclude_none=True)
    if not metrics:
        raise HTTPException(422, "Enter at least one metric.")
    if not publishing.record_feedback(tenant, str(publication_id), metrics):
        raise HTTPException(404, "Published item not found.")
    sync_publication_signals(tenant, str(publication_id))
    return {"recorded": True}


@app.post("/v1/publications/{publication_id}/metrics")
def refresh_metrics(publication_id: UUID, tenant: Tenant):
    limit(tenant)
    try:
        metrics = publishing.fetch_metrics(tenant, str(publication_id))
    except publishing_accounts.ConnectionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, "Metrics are unavailable from this platform or permission is missing.") from exc
    sync_publication_signals(tenant, str(publication_id))
    return {"metrics":metrics}


def sync_publication_signals(tenant, publication_id):
    publication = publishing.get_publication(tenant, publication_id)
    if publication and (run := store.get_job(tenant, publication["job_id"])):
        if idea_id := run["input"].get("idea_id"):
            sync_idea(tenant, idea_id)
        if thought_id := run["input"].get("thought_leadership_id"):
            sync_thought(tenant, thought_id)


@app.get("/v1/analytics")
def analytics(tenant: Tenant):
    return publishing.learning_context(tenant)
