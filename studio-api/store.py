import os
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import JSON, Column, DateTime, MetaData, String, Table, create_engine, insert, select, update, text

DATABASE_URL = os.getenv("STUDIO_DATABASE_URL", "sqlite:///studio.sqlite3")
REDIS_URL = os.getenv("STUDIO_REDIS_URL", "")
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
schema = MetaData()
jobs = Table(
    "studio_jobs", schema,
    Column("id", String(36), primary_key=True),
    Column("tenant", String(64), nullable=False, index=True),
    Column("stage", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("input", JSON, nullable=False),
    Column("result", JSON, nullable=True),
    Column("error", String(400), nullable=True),
)
audit = Table(
    "studio_audit", schema,
    Column("id", String(36), primary_key=True),
    Column("tenant", String(64), nullable=False),
    Column("job_id", String(36), nullable=False, index=True),
    Column("event", String(32), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
article_lifecycle = Table(
    "studio_article_lifecycle", schema,
    Column("tenant", String(64), primary_key=True),
    Column("job_id", String(36), primary_key=True),
    Column("state", String(16), nullable=False),
    Column("previous", String(16)),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
author_profiles = Table("studio_author_profiles", schema,
    Column("tenant", String(64), primary_key=True),
    Column("profile", JSON, nullable=False))


def article_scope(table, tenant, job_id):
    return (table.c.tenant == tenant) & (table.c.job_id == job_id)


def article_state(connection, tenant, job_id):
    return connection.execute(select(article_lifecycle.c.state).where(
        article_scope(article_lifecycle, tenant, job_id))).scalar_one_or_none()


def lock_article(connection, tenant, job_id):
    # Serialize article changes and publication claims on both SQLite and PostgreSQL.
    scope = (jobs.c.tenant == tenant) & (jobs.c.id == job_id)
    return connection.execute(update(jobs).where(scope).values(stage=jobs.c.stage)
                              .returning(*jobs.c)).mappings().first()


def in_recycle_bin():
    return select(article_lifecycle.c.job_id).where(
        article_lifecycle.c.tenant == jobs.c.tenant, article_lifecycle.c.job_id == jobs.c.id,
        article_lifecycle.c.state == "deleted",
    ).exists()


def now():
    return datetime.now(timezone.utc)


def init_db():
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(38146619)"))
        schema.create_all(connection)


def record(connection, tenant, job_id, event):
    connection.execute(insert(audit).values(id=str(uuid4()), tenant=tenant, job_id=job_id, event=event, created_at=now()))


def create_job(tenant, payload):
    job_id = str(uuid4())
    with engine.begin() as connection:
        connection.execute(insert(jobs).values(id=job_id, tenant=tenant, stage="queued", created_at=now(), input=payload))
        record(connection, tenant, job_id, "queued")
    return job_id


def transition(tenant, job_id, stage, expected=None, **values):
    statement = update(jobs).where(jobs.c.id == job_id, jobs.c.tenant == tenant)
    if expected is not None:
        statement = statement.where(jobs.c.stage == expected)
    with engine.begin() as connection:
        changed = connection.execute(statement.values(stage=stage, **values)).rowcount == 1
        if changed:
            record(connection, tenant, job_id, stage)
        return changed


def get_job(tenant, job_id):
    with engine.connect() as connection:
        row = connection.execute(select(jobs).where(jobs.c.id == job_id, jobs.c.tenant == tenant)).mappings().first()
        return dict(row) if row else None


def list_jobs(tenant):
    fields = (jobs.c.id, jobs.c.stage, jobs.c.created_at, jobs.c.input, jobs.c.error)
    with engine.connect() as connection:
        query = select(*fields).where(jobs.c.tenant == tenant).order_by(jobs.c.created_at.desc()).limit(50)
        return [dict(row) for row in connection.execute(query).mappings()]


def knowledge_sources(tenant, q="", domain=""):
    sources = {}
    terms = q.casefold().split()
    with engine.connect() as connection:
        query = select(jobs.c.input, jobs.c.result).where(jobs.c.tenant == tenant, jobs.c.stage == "ready",
                                                           ~in_recycle_bin()).order_by(jobs.c.created_at.desc()).limit(50)
        for spec, result in connection.execute(query):
            if domain and domain != spec["domain"]:
                continue
            for source in result.get("sources", []):
                if source.get("kind") == "upload":
                    continue
                text_to_search = " ".join([source["title"], source["url"], source["excerpt"]]).casefold()
                if all(term in text_to_search for term in terms):
                    sources.setdefault(source["url"], source)
    return list(sources.values())[:100]


def custom_styles(tenant):
    with engine.connect() as connection:
        query = select(jobs.c.id, jobs.c.input, jobs.c.result).where(jobs.c.tenant == tenant, jobs.c.stage == "ready",
                                                                     ~in_recycle_bin()).order_by(jobs.c.created_at.desc()).limit(50)
        rows = connection.execute(query).all()
    return [{"id": job_id, "name": spec["topic"], "signature": result["style_signature"]} for job_id, spec, result in rows
            if result and result.get("style_signature") and not spec.get("style_run")]


def fail_interrupted_local_jobs():
    with engine.begin() as connection:
        statement = update(jobs).where(jobs.c.stage.notin_(("ready", "failed", "resumable"))).values(
            stage="failed", error="The local worker stopped before this run finished. Retry the run.",
        ).returning(jobs.c.tenant, jobs.c.id)
        for tenant, job_id in connection.execute(statement).all():
            record(connection, tenant, job_id, "failed")
