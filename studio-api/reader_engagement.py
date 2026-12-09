from sqlalchemy import JSON, Column, Integer, String, Table, select

import store
import provider_registry
from article_state import checkpoints


READING = Table("studio_article_reading", store.schema,
    Column("tenant", String(64), primary_key=True),
    Column("job_id", String(36), primary_key=True),
    Column("viewer", String(36), primary_key=True),
    Column("revision", Integer, primary_key=True),
    Column("metrics", JSON, nullable=False))


def record(tenant, job_id, viewer, revision, metrics):
    with store.engine.begin() as connection:
        job = store.lock_article(connection, tenant, job_id)
        if not job or not job["result"] or store.article_state(connection, tenant, job_id) in {"archived", "deleted"}:
            return False
        if job["result"].get("revision", 0) != revision:
            return False
        keys = dict(tenant=tenant, job_id=job_id, viewer=viewer, revision=revision)
        scope = [READING.c[key] == value for key, value in keys.items()]
        old = connection.execute(select(READING.c.metrics).where(*scope)).scalar_one_or_none() or {}
        incoming = {key: max(value, old.get(key, 0)) for key, value in metrics.items() if key not in {"liked", "bookmarked"}}
        incoming.update(liked=metrics["liked"], bookmarked=metrics["bookmarked"])
        statement = provider_registry._insert(READING).values(**keys, metrics=incoming)
        connection.execute(statement.on_conflict_do_update(
            index_elements=[READING.c[key] for key in keys], set_={"metrics": incoming}))
    return True


def summarize(samples):
    sessions = len(samples)
    return {
        "reading_sessions": sessions,
        "average_reading_seconds": round(sum(s["seconds"] for s in samples) / sessions),
        "average_scroll_depth": round(sum(s["depth"] for s in samples) / sessions),
        "completion_rate": round(100 * sum(s["depth"] >= 95 for s in samples) / sessions, 1),
        "click_through_rate": round(100 * sum(s["clicks"] > 0 for s in samples) / sessions, 1),
        "likes": sum(s["liked"] for s in samples),
        "bookmarks": sum(s["bookmarked"] for s in samples),
        "shares": sum(s["shares"] for s in samples),
    }


def insights(tenant):
    with store.engine.connect() as connection:
        jobs = store.jobs
        rows = connection.execute(select(READING.c.job_id, READING.c.revision, READING.c.metrics,
            jobs.c.input, jobs.c.result, checkpoints.c.payload.label("story"))
            .join(jobs, (jobs.c.id == READING.c.job_id) & (jobs.c.tenant == READING.c.tenant))
            .outerjoin(checkpoints, (checkpoints.c.tenant == jobs.c.tenant) & (checkpoints.c.article_id == jobs.c.id)
                       & (checkpoints.c.name == "story"))
            .where(READING.c.tenant == tenant, ~store.in_recycle_bin())
            .order_by(jobs.c.created_at.desc()).limit(1000)).mappings()
        groups = {}
        for row in rows:
            result = row["result"]
            if not result or row["revision"] != result.get("revision", 0):
                continue
            group = groups.setdefault(row["job_id"], {"input": row["input"], "body": result["article"],
                                                      "story": row["story"] or {}, "samples": []})
            group["samples"].append(row["metrics"])
    output = []
    for job_id, group in groups.items():
        details = group["input"]
        hook = next((part.strip() for part in group["body"].splitlines()
                     if part.strip() and not part.lstrip().startswith(("#", "!", "["))), "")
        writing = details.get("writing") or {}
        story = group["story"]
        output.append({"id": job_id, "topic": details["topic"], "hook": hook[:180],
                       "format": writing.get("writing_mode"), "style": writing.get("tone"),
                       "scenario": story.get("scenario", "")[:160], "example": story.get("beginner_example", "")[:160],
                       **summarize(group["samples"])})
    return output


def learning_context(tenant):
    candidates = [row for row in insights(tenant) if row["reading_sessions"] >= 3]
    ranked = sorted(candidates, key=lambda row: (row["completion_rate"], row["average_reading_seconds"]), reverse=True)
    return [{key: row[key] for key in ("hook", "format", "style", "scenario", "example", "completion_rate")} for row in ranked[:3]]
