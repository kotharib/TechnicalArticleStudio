from difflib import SequenceMatcher
import re
from uuid import uuid4

from sqlalchemy import JSON, Column, Integer, String, Table, Text, and_, case, delete, insert, select, update

import diagram_rendering as diagrams
import publishing
import publishing_accounts
import store
from agents import visual_content_agent as visuals
from agents.educational_editorial import AuthorProfile
from reader_experience import ReaderExperienceReviewer
from article_state import checkpoints, sections


class LibraryError(ValueError):
    pass


VERSIONS = Table(
    "studio_article_versions", store.schema,
    Column("tenant", String(64), primary_key=True),
    Column("job_id", String(36), primary_key=True),
    Column("revision", Integer, primary_key=True),
    Column("title", String(240), nullable=False),
    Column("article", Text, nullable=False),
    Column("note", JSON, nullable=False),
)


def _current_version(item):
    result = item["result"] or {}
    return {
        "revision": result.get("revision", 0),
        "title": item["input"]["topic"],
        "article": result.get("article", ""),
        "note": result.get("version_note") or {"kind": "existing", "at": item["created_at"].isoformat()},
    }


def list_versions(tenant, identifier, item, offset=0, limit=25):
    current = _current_version(item)
    query = select(VERSIONS.c.revision, VERSIONS.c.title, VERSIONS.c.note).where(
        _scope(VERSIONS, tenant, identifier), VERSIONS.c.revision < current["revision"]
    ).order_by(VERSIONS.c.revision.desc()).offset(max(0, offset-1)).limit(limit - int(offset == 0))
    with store.engine.connect() as connection:
        previous = [dict(row) for row in connection.execute(query).mappings()]
    return [{key: value for key, value in current.items() if key != "article"}, *previous] if not offset else previous


def version(tenant, identifier, item, number):
    current = _current_version(item)
    if number == current["revision"]:
        return current
    if number > current["revision"]:
        return None
    with store.engine.connect() as connection:
        row = connection.execute(select(VERSIONS).where(_scope(VERSIONS, tenant, identifier),
            VERSIONS.c.revision == number)).mappings().first()
    return {key: row[key] for key in current} if row else None


def compare_versions(before, after):
    original = before.splitlines()
    revised = after.splitlines()
    spans = SequenceMatcher(None, original, revised).get_opcodes()
    return [
        {"before_line": start + 1, "after_line": new_start + 1,
         "before": original[start:end], "after": revised[new_start:new_end]}
        for tag, start, end, new_start, new_end in spans if tag != "equal"
    ]


def profile(tenant):
    table = store.author_profiles
    with store.engine.connect() as connection:
        saved = connection.execute(select(table.c.profile).where(table.c.tenant == tenant)).scalar_one_or_none()
    return AuthorProfile.model_validate(saved or {}).model_dump()


def save_profile(tenant, preferences):
    with store.engine.begin() as connection:
        table = store.author_profiles
        statement = publishing.registry._insert(table).values(tenant=tenant, profile=preferences)
        connection.execute(statement.on_conflict_do_update(index_elements=[table.c.tenant], set_={"profile": preferences}))
    return preferences


def list_articles(tenant, view, limit=100, offset=0):
    jobs, lifecycle, publications = store.jobs, store.article_lifecycle, publishing.PUBLICATIONS
    shipped = select(publications.c.id).where(
        publications.c.tenant == tenant, publications.c.job_id == jobs.c.id, publications.c.status == "published"
    ).exists()
    status = case(
        (lifecycle.c.state.is_not(None), lifecycle.c.state), (shipped, "published"), else_="draft"
    ).label("article_status")
    query = select(jobs.c.id, jobs.c.stage, jobs.c.created_at, jobs.c.input, jobs.c.error, status).outerjoin(
        lifecycle, and_(lifecycle.c.tenant == jobs.c.tenant, lifecycle.c.job_id == jobs.c.id)
    ).where(jobs.c.tenant == tenant)
    if view == "active":
        query = query.where(status.in_(("draft", "published")))
    elif view != "all":
        query = query.where(status == view)
    with store.engine.connect() as connection:
        ordered = query.order_by(jobs.c.created_at.desc(), jobs.c.id).limit(limit).offset(offset)
        return [dict(row) for row in connection.execute(ordered).mappings()]


def status(tenant, identifier):
    table = publishing.PUBLICATIONS
    with store.engine.connect() as connection:
        explicit = store.article_state(connection, tenant, identifier)
        if explicit:
            return explicit
        published = connection.execute(select(table.c.id).where(store.article_scope(table, tenant, identifier),
                                                               table.c.status == "published").limit(1)).first()
    return "published" if published else "draft"


def _scope(table, tenant, identifier):
    key = "article_id" if "article_id" in table.c else "job_id"
    return (table.c.tenant == tenant) & (table.c[key] == identifier)


def _change(connection, tenant, identifier, state, previous=None):
    table = store.article_lifecycle
    fields = dict(state=state, previous=previous, updated_at=store.now())
    if state is None:
        connection.execute(delete(table).where(_scope(table, tenant, identifier)))
    elif not connection.execute(update(table).where(_scope(table, tenant, identifier)).values(**fields)).rowcount:
        connection.execute(insert(table).values(tenant=tenant, job_id=identifier, **fields))


def _pending_delivery(connection, tenant, identifier):
    table = publishing.PUBLICATIONS
    return connection.execute(select(table.c.id).where(
        _scope(table, tenant, identifier), table.c.status.in_(("scheduled", "queued", "sending"))
    ).limit(1)).first()


def change_state(tenant, identifier, action, confirmed=False):
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            return False
        if item["stage"] not in {"ready", "resumable", "failed"}:
            raise LibraryError("Wait for generation to finish before changing the article status.")
        table = store.article_lifecycle
        row = connection.execute(select(table).where(_scope(table, tenant, identifier))).mappings().first()
        state = row["state"] if row else None
        if action in {"archive", "trash"}:
            if state == "deleted":
                raise LibraryError("Restore this article before changing its status.")
            if _pending_delivery(connection, tenant, identifier):
                raise LibraryError("Cancel scheduled deliveries or wait for active delivery before changing the article status.")
            if item["result"] and "reader_improvement" in item["result"]:
                output = {key: value for key, value in item["result"].items() if key != "reader_improvement"}
                connection.execute(update(store.jobs).where(store.jobs.c.tenant == tenant, store.jobs.c.id == identifier)
                                   .values(result=output))
            if action == "archive":
                _change(connection, tenant, identifier, "archived", row["previous"] if state == "archived" else state)
            else:
                _change(connection, tenant, identifier, "deleted", state)
        elif action == "restore":
            if state not in {"archived", "deleted"}:
                raise LibraryError("Only archived or deleted articles can be restored.")
            _change(connection, tenant, identifier, row["previous"])
        elif action == "purge":
            if state != "deleted" or not confirmed:
                raise LibraryError("Move the article to the Recycle Bin and confirm permanent deletion.")
            _purge(connection, tenant, identifier)
        if action != "purge":
            store.record(connection, tenant, identifier, f"article_{action}")
    return True


def _purge(connection, tenant, identifier):
    from reader_engagement import READING

    publications = publishing.PUBLICATIONS
    publication_ids = select(publications.c.id).where(_scope(publications, tenant, identifier))
    bindings = publishing_accounts.BINDINGS
    connection.execute(delete(bindings).where(bindings.c.tenant == tenant, bindings.c.publication_id.in_(publication_ids)))
    for table in (publications, checkpoints, sections, READING, store.audit, store.article_lifecycle, VERSIONS):
        connection.execute(delete(table).where(_scope(table, tenant, identifier)))
    connection.execute(delete(diagrams.assets).where(_scope(diagrams.assets, tenant, identifier), ~diagrams.assets.c.public))
    connection.execute(delete(visuals.MEDIA).where(_scope(visuals.MEDIA, tenant, identifier), ~visuals.MEDIA.c.approved))
    # Preserve released images used by existing remote posts and remove internal authoring metadata.
    connection.execute(update(diagrams.assets).where(_scope(diagrams.assets, tenant, identifier)).values(source=""))
    connection.execute(update(visuals.MEDIA).where(_scope(visuals.MEDIA, tenant, identifier)).values(prompt="", description=""))
    connection.execute(delete(store.jobs).where(store.jobs.c.id == identifier, store.jobs.c.tenant == tenant))


def _manual_review(article, length, quality_enabled):
    return {
        "scores": {}, "score": None, "word_count": len(article.split()), "target_words": length,
        "unknown_citations": [], "unsupported_claims": [], "cited_sources": [], "requires_review": True,
        "quality_gate": {"enabled": quality_enabled, "passed": False,
                         "findings": ["Run an editorial quality check for this revision."]},
    }


def create_draft(tenant, payload):
    article = f"# {payload['topic']}"
    output = {"article": article, "review": _manual_review(article, payload["length"], payload["writing"]["world_class_mode"]),
              "sources": [], "synthesis": {}, "seo": {}, "diagrams": [], "media_assets": [],
              "derivatives": {}, "series": [], "warnings": []}
    identifier = str(uuid4())
    with store.engine.begin() as connection:
        connection.execute(insert(store.jobs).values(id=identifier, tenant=tenant, created_at=store.now(),
                                                      stage="ready", input=payload, result=output))
        store.record(connection, tenant, identifier, "article_draft")
    return identifier


def edit(tenant, identifier, title, body, revision, *, improvement=None, restore=None, outline_order=None, selected_changes=None):
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            return False
        state = store.article_state(connection, tenant, identifier)
        if state in {"archived", "deleted"} or item["stage"] != "ready" or not item["result"]:
            raise LibraryError("Only active, completed articles can be edited.")
        if _pending_delivery(connection, tenant, identifier):
            raise LibraryError("Cancel scheduled deliveries or wait for active delivery before editing.")
        payload, output = dict(item["input"]), dict(item["result"])
        if output.get("revision", 0) != revision:
            raise LibraryError("This article changed. Reload it before saving.")
        note = {"kind": "manual", "at": store.now().isoformat()}
        if improvement:
            proposal = output.get("reader_improvement") or {}
            if proposal.get("status") != "ready" or proposal.get("attempt") != improvement or not proposal.get("changed_blocks"):
                raise LibraryError("Choose the current improvement preview with proposed changes.")
            if proposal.get("integrity_checked") is not True:
                raise LibraryError("Regenerate a preview that passed validation before applying.")
            if proposal.get("instruction"):
                if proposal.get("integrity_checked") is not True or proposal.get("revision") != revision:
                    raise LibraryError("Choose a Copilot preview that passed its checks for this revision.")
                note.update(kind="copilot", instruction=proposal["instruction"], scope=proposal.get("target_label", "Whole article"))
            else:
                note["kind"] = "improvement"
            article = diagrams.clean_markdown(proposal["article"])
            if proposal.get("changes"):
                import article_improvement
                from agents.document_editor import is_structure_request
                try:
                    article = article_improvement.selected_article(output["article"],proposal["changes"],selected_changes)
                    article_improvement.validate_revision(output["article"],article,tenant,identifier,connection=connection,
                        preserve_citations=not bool(proposal.get("instruction") and is_structure_request(proposal["instruction"])))
                except ValueError as exc:
                    raise LibraryError(str(exc)) from exc
                note.update(changes=[c["id"] for c in proposal["changes"] if selected_changes is None or c["id"] in selected_changes],
                            mode=proposal.get("mode"),attempt=improvement)
            if proposal.get("article_title"):
                payload["topic"] = proposal["article_title"]
            extra_assets = [a for a in proposal.get("media_assets", []) if a.get("image_url") in article]
            if extra_assets:
                ids = [asset["asset_id"] for asset in extra_assets]
                rows = connection.execute(select(visuals.MEDIA.c.id).where(
                    _scope(visuals.MEDIA, tenant, identifier), visuals.MEDIA.c.id.in_(ids))).scalars()
                if set(rows) != set(ids):
                    raise LibraryError("The proposed visual assets are unavailable. Regenerate the preview.")
                output["media_assets"] = [*output.get("media_assets", []), *extra_assets]
        elif restore is not None:
            previous = connection.execute(select(VERSIONS.c.article, VERSIONS.c.title).where(
                _scope(VERSIONS, tenant, identifier), VERSIONS.c.revision == restore)).mappings().first()
            if not previous or restore >= revision:
                raise LibraryError("Choose an earlier version of this article.")
            article = diagrams.clean_markdown(previous["article"])
            payload["topic"] = previous["title"]
            note.update(kind="restore", restored_from=restore)
        elif outline_order is not None:
            from agents.document_editor import DocumentEditError, DocumentEditorAgent

            try:
                article = DocumentEditorAgent(output["article"]).reorder(outline_order)
            except DocumentEditError as exc:
                raise LibraryError(str(exc)) from exc
            note["kind"] = "outline"
        else:
            payload["topic"] = title
            body = diagrams.clean_markdown(body)
            body = re.sub(r"\A# [^\n]*(?:\n+|$)", "", body.strip(), count=1)
            article = f"# {title}\n\n{body}".rstrip()
        current = _current_version(item)
        connection.execute(insert(VERSIONS).values(tenant=tenant, job_id=identifier, **current))
        if improvement:
            ids = {m[3] for m in diagrams.IMAGE_REF.finditer(article)}
            rows = connection.execute(select(diagrams.assets).where(_scope(diagrams.assets,tenant,identifier),diagrams.assets.c.id.in_(ids))).mappings()
            output["diagrams"] = [diagrams.asset_details(row) for row in rows]
            if any(a.get("action")=="heading" for a in proposal.get("plan",[])):
                from agents.document_editor import outline
                before,after = outline(output["article"])[1],outline(article)[1]
                if len(before)==len(after):
                    names = {a.title:b.title for a,b in zip(before,after)}
                    output["diagram_report"] = [{**entry,"section":names.get(entry["section"],entry["section"])} for entry in output.get("diagram_report",[])]
        needs_storytelling_review = "storytelling_review" in output.get("review", {})
        output.update(article=article, version_note=note, review=_manual_review(article, payload["length"],
                      (payload.get("writing") or {}).get("world_class_mode", False)), revision=revision+1,
                      derivatives={}, seo={})
        if needs_storytelling_review:
            output["review"]["storytelling_review"] = {"revision": revision+1, "passed": False,
                "findings": ["Run the storytelling quality check for this revision."]}
        output.pop("humanization", None)
        if improvement:
            report = proposal.get("quality_report", {}) if selected_changes is None or set(selected_changes)=={c["id"] for c in proposal.get("changes",[])} else {}
            output["review"]["reader_experience"] = ReaderExperienceReviewer.review(
                article, report, output.get("media_assets", []), output.get("diagrams", []))
        for key in ("review_started", "review_status", "review_attempt", "reader_improvement"):
            output.pop(key, None)
        connection.execute(update(store.jobs).where(store.jobs.c.id == identifier, store.jobs.c.tenant == tenant)
                           .values(input=payload, result=output))
        connection.execute(delete(checkpoints).where(_scope(checkpoints, tenant, identifier),
                                                     checkpoints.c.name == "editorial_review"))
        # Existing unsent copy may contain a superseded version of the article.
        publications = publishing.PUBLICATIONS
        connection.execute(update(publications).where(_scope(publications, tenant, identifier),
                                                       publications.c.status.in_(("draft", "failed")))
                           .values(status="stale", error="Article revised. Update the publication draft before delivery."))
        store.record(connection, tenant, identifier, {
            "restore": "article_version_restored", "copilot": "article_copilot_applied", "outline": "article_outline_reordered",
        }.get(note["kind"], "article_edited"))
    return True


def clone(tenant, identifier):
    with store.engine.begin() as connection:
        item = store.lock_article(connection, tenant, identifier)
        if not item:
            return None
        if item["stage"] != "ready" or store.article_state(connection, tenant, identifier) == "deleted":
            raise LibraryError("Only completed articles outside the Recycle Bin can be cloned.")
        new_id = str(uuid4())
        payload, output = dict(item["input"]), dict(item["result"])
        payload.pop("idea_id", None)
        payload.pop("thought_leadership_id", None)
        payload["topic"] = f"{payload['topic'][:232]} (copy)"
        remap = {}
        for table, public_key in ((diagrams.assets, "public"), (visuals.MEDIA, "approved")):
            for row in connection.execute(select(table).where(_scope(table, tenant, identifier))).mappings().all():
                key = "article_id" if table is visuals.MEDIA else "job_id"
                remap[row["id"]] = str(uuid4())
                connection.execute(insert(table).values({**row, "id": remap[row["id"]], key: new_id, public_key: False}))
        def replace(value):
            if isinstance(value, str):
                for old, new in remap.items():
                    value = value.replace(old, new)
            elif isinstance(value, dict):
                value = {key: replace(entry) for key, entry in value.items()}
            elif isinstance(value, list):
                value = [replace(entry) for entry in value]
            return value
        output = replace(output)
        output["article"] = re.sub(r"\A# [^\n]+", lambda _: "# " + payload["topic"], output["article"], count=1)
        output["revision"] = 0
        for key in ("review_started", "review_status", "review_attempt", "reader_improvement", "version_note"):
            output.pop(key, None)
        connection.execute(insert(store.jobs).values(id=new_id, tenant=tenant, created_at=store.now(),
                                                      stage="ready", input=payload, result=output))
        store.record(connection, tenant, new_id, "article_cloned")
        return new_id
