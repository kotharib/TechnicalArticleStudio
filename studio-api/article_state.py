from enum import StrEnum

from sqlalchemy import JSON, Column, DateTime, Integer, String, Table, insert, select, update

import store


class ArticleState(StrEnum):
    DRAFT = "draft"
    RESEARCHING = "researching"
    GENERATING_OUTLINE = "generating_outline"
    OUTLINE_GENERATED = "outline_generated"
    GENERATING_SECTION = "generating_section"
    SECTION_COMPLETED = "section_completed"
    GENERATING_EXAMPLES = "generating_examples"
    GENERATING_VISUALS = "generating_visuals"
    DIAGRAM_GENERATION = "diagram_generation"
    COLLECTING_REFERENCES = "collecting_references"
    REVIEWING = "reviewing"
    COMPOSING = "composing"
    HUMANIZING = "humanizing"
    PACKAGING = "packaging"
    COMPLETED = "completed"
    FAILED = "failed"
    RESUMABLE = "resumable"


checkpoints = Table("studio_article_checkpoints", store.schema,
    Column("tenant", String(64), primary_key=True), Column("article_id", String(36), primary_key=True),
    Column("name", String(80), primary_key=True), Column("payload", JSON, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False))
sections = Table("studio_article_sections", store.schema,
    Column("tenant", String(64), primary_key=True), Column("article_id", String(36), primary_key=True),
    Column("position", Integer, primary_key=True), Column("section_name", String(180), nullable=False),
    Column("generation_status", String(20), nullable=False), Column("completion_percentage", Integer, nullable=False),
    Column("last_generated_at", DateTime(timezone=True)), Column("plan", JSON, nullable=False), Column("draft", JSON, nullable=False))

MILESTONES = {"research": "References retrieved", "synthesis": "Evidence synthesized", "outline": "Outline generated",
              "plan": "Sections planned", "examples": "Code samples generated", "visual_assets": "Visual assets generated", "diagrams": "Diagrams rendered",
              "references": "References collected", "composition": "Article assembled", "humanization": "Humanization complete", "review": "Review complete",
              "packaging": "Outputs prepared"}


class ArticleStateManager:
    def __init__(self, tenant, article_id):
        self.tenant = tenant
        self.article_id = article_id

    def _scope(self, table):
        return (table.c.tenant == self.tenant) & (table.c.article_id == self.article_id)

    def get(self, name):
        with store.engine.connect() as connection:
            return connection.execute(select(checkpoints.c.payload).where(self._scope(checkpoints), checkpoints.c.name == name)).scalar_one_or_none()

    def save(self, name, payload):
        fields = {"payload": payload, "updated_at": store.now()}
        with store.engine.begin() as connection:
            statement = update(checkpoints).where(self._scope(checkpoints), checkpoints.c.name == name).values(**fields)
            if not connection.execute(statement).rowcount:
                connection.execute(insert(checkpoints).values(tenant=self.tenant, article_id=self.article_id, name=name, **fields))
        return payload

    def once(self, name, operation):
        previous = self.get(name)
        return previous if previous is not None else self.save(name, operation())

    def phase(self, phase, section=None, unit=None):
        self.save("progress", {"phase": phase, "current_section": section, "current_unit": unit})

    def initialize_sections(self, plan):
        with store.engine.begin() as connection:
            if connection.execute(select(sections.c.position).where(self._scope(sections)).limit(1)).first():
                return
            connection.execute(insert(sections), [dict(tenant=self.tenant, article_id=self.article_id,
                position=index, section_name=item["section_name"], generation_status="pending", completion_percentage=0,
                plan=item, draft=[{"body": "", "done": False, "elapsed_seconds": 0} for _ in item["units"]]) for index, item in enumerate(plan)])

    def list_sections(self):
        with store.engine.connect() as connection:
            rows = connection.execute(select(sections).where(self._scope(sections)).order_by(sections.c.position)).mappings()
            return [dict(row) for row in rows]

    def save_section(self, section):
        draft = section["draft"]
        units = section["plan"]["units"]
        finished = all(part["done"] for part in draft)
        progress = sum(unit["words"] if part["done"] else min(len(part["body"].split()), unit["words"] * .99)
                       for unit,part in zip(units,draft,strict=True))
        status = "completed" if finished else "in_progress"
        with store.engine.begin() as connection:
            connection.execute(update(sections).where(self._scope(sections), sections.c.position == section["position"])
                               .values(draft=draft, generation_status=status, last_generated_at=store.now(),
                                       completion_percentage=100 if finished else min(99, int(100 * progress / section["plan"]["target_word_count"]))))

    def progress(self, job_stage):
        info = self.get("progress")
        if not info:
            return None
        current_phase = info["phase"]
        if job_stage in {"ready", "failed", "resumable", "queued"}:
            info = {**info, "phase": {"ready": ArticleState.COMPLETED, "failed": ArticleState.FAILED,
                                     "resumable": ArticleState.RESUMABLE, "queued": ArticleState.DRAFT}[job_stage]}
        with store.engine.connect() as connection:
            saved = set(connection.execute(select(checkpoints.c.name).where(self._scope(checkpoints))).scalars())
        records = self.list_sections()
        total_units = sum(len(row["draft"]) for row in records)
        completed = [part for row in records for part in row["draft"] if part["done"]]
        finished_reviews = sum(f"review:{row['position']}" in saved for row in records)
        done_milestones = [label for key,label in MILESTONES.items() if key in saved]
        total = len(MILESTONES) + total_units + len(records)
        humanization = self.get("humanization_progress") if job_stage == "humanization" else None
        done = len(done_milestones) + len(completed) + finished_reviews
        if humanization and "humanization" not in saved:
            done += humanization["percentage"] / 100
        if job_stage == "ready":
            percent = 100
        elif records:
            percent = min(99, 8 + int(92 * (done-4) / (total-4)))
        else:
            percent = min(8, len(done_milestones)*2)
        average = sum(part.get("elapsed_seconds", 0) for part in completed) / len(completed) if completed else 0
        eta = int(average * (total-done)) if average > 0 and job_stage not in {"ready","failed","resumable","queued"} else None
        tracked = [{key:row[key] for key in ("section_name", "generation_status", "completion_percentage", "last_generated_at")} for row in records]
        return {**info, "checkpoint_phase": current_phase, "percentage": percent, "eta_seconds": eta,
                "remaining_sections": sum(row["generation_status"] != "completed" for row in records),
                "sections": tracked, "milestones": done_milestones, "humanization": humanization}


def recover_interrupted_articles():
    has_checkpoint = select(checkpoints.c.name).where(checkpoints.c.tenant == store.jobs.c.tenant,
                                                       checkpoints.c.article_id == store.jobs.c.id).exists()
    with store.engine.begin() as connection:
        statement = update(store.jobs).where(store.jobs.c.stage.notin_(("ready", "failed", "resumable")), has_checkpoint).values(
            stage="resumable", error="The worker stopped. Continue from the last saved checkpoint.",
        ).returning(store.jobs.c.tenant, store.jobs.c.id)
        for tenant,identifier in connection.execute(statement).all():
            store.record(connection, tenant, identifier, "resumable")
