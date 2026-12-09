from celery import Celery
from celery.signals import worker_process_init
from sqlalchemy import text
from uuid import UUID
import os

from agents import ideation_agent, thought_leadership_engine
import publishing
import store
import studio_auth
import telemetry
import workflow

celery = Celery("technical-studio", broker=store.REDIS_URL or "memory://")
celery.conf.update(
    task_ignore_result=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_transport_options={"visibility_timeout": 43200},
    beat_schedule={"dispatch-publications": {"task": "studio.publish_due", "schedule": 30},
                   "daily-ideas": {"task": "studio.daily_ideas", "schedule": 3600}},
)


@worker_process_init.connect
def configure_worker_telemetry(**kwargs):
    telemetry.configure()


@celery.task(name="studio.generate", reject_on_worker_lost=True)
def generate(tenant, job_id):
    with telemetry.tracer.start_as_current_span("studio.generate", attributes={"studio.job.id": job_id}):
        if store.engine.dialect.name != "postgresql":
            workflow.run_job(tenant, job_id)
            return
        lock_key = int.from_bytes(UUID(job_id).bytes[:8], "big", signed=True)
        with store.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            if not connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key}).scalar_one():
                return
            try:
                item = store.get_job(tenant, job_id)
                if item and item["stage"] in {"starting", "research", "synthesis", "writing", "humanization", "review", "packaging"}:
                    store.transition(tenant, job_id, "queued", expected=item["stage"])
                workflow.run_job(tenant, job_id)
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})


@celery.task(name="studio.publish")
def publish(tenant, publication_id):
    with telemetry.tracer.start_as_current_span("studio.publish", attributes={"studio.publication.id": publication_id}):
        publishing.send(tenant, publication_id)


@celery.task(name="studio.check_quality")
def check_quality(tenant, identifier, revision, attempt):
    workflow.review_revision(tenant, identifier, revision, attempt)


@celery.task(name="studio.improve_article")
def improve_article(tenant, identifier, revision, attempt, options):
    workflow.improve_revision(tenant, identifier, revision, attempt, options)


@celery.task(name="studio.publish_due")
def publish_due():
    publishing.publish_due()


@celery.task(name="studio.discover_ideas")
def discover_ideas(tenant, identifier):
    ideation_agent.run_discovery(tenant, identifier)


@celery.task(name="studio.daily_ideas")
def daily_ideas():
    if studio_auth.effective_mode() == "sso":
        # Authenticated workspaces request their own recommendations.
        return
    tenant = os.getenv("STUDIO_TENANT", "local")
    identifier, created = ideation_agent.start_run(tenant, "ai", "", daily=True)
    if created:
        ideation_agent.run_discovery(tenant, identifier)


@celery.task(name="studio.sync_idea")
def sync_idea(tenant, identifier):
    ideation_agent.sync_selected(tenant, identifier)


@celery.task(name="studio.analyze_thought_leadership")
def analyze_thought_leadership(tenant, identifier):
    with telemetry.tracer.start_as_current_span("studio.thought_leadership", attributes={"studio.batch.id": identifier}):
        thought_leadership_engine.run_batch(tenant, identifier)


@celery.task(name="studio.sync_thought_leadership")
def sync_thought_leadership(tenant, identifier):
    thought_leadership_engine.sync_card(tenant, identifier)
