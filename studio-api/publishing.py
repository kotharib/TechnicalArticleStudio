import os
import logging
import re
from textwrap import shorten
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from markdown_it import MarkdownIt
from sqlalchemy import JSON, Column, DateTime, String, Table, UniqueConstraint, case, insert, select, update

import store
import studio_auth
import vectors
import section_diagrams
import diagram_rendering as diagrams
import publishing_accounts as accounts
import provider_registry as registry
import platform_adapters
from agents import visual_content_agent as visuals
from article_state import checkpoints

PUBLICATIONS = Table(
    "studio_publications", store.schema,
    Column("id", String(36), primary_key=True), Column("tenant", String(64), nullable=False),
    Column("job_id", String(36), nullable=False), Column("platform", String(24), nullable=False),
    Column("status", String(24), nullable=False), Column("due_at", DateTime(timezone=True)),
    Column("published_at", DateTime(timezone=True)), Column("snapshot", JSON, nullable=False),
    Column("feedback", JSON), Column("remote_id", String(400)), Column("error", String(400)),
    UniqueConstraint("tenant", "job_id", "platform"),
)
SETTINGS = {
    "LinkedIn": ("STUDIO_LINKEDIN_TOKEN", "STUDIO_LINKEDIN_AUTHOR", "STUDIO_LINKEDIN_VERSION"),
    "Dev.to": ("STUDIO_DEVTO_KEY",),
    "Hashnode": ("STUDIO_HASHNODE_TOKEN", "STUDIO_HASHNODE_PUBLICATION"),
    "WordPress": ("STUDIO_WORDPRESS_URL", "STUDIO_WORDPRESS_USER", "STUDIO_WORDPRESS_PASSWORD"),
    "Medium": ("STUDIO_MEDIUM_TOKEN", "STUDIO_MEDIUM_AUTHOR"),
}
PLATFORMS = list(accounts.SLUG_BY_NAME)
SOCIAL_LIMITS = {"LinkedIn":3000,"Facebook Pages":5000,"X":280,"Threads":500,"Bluesky":300}


def configured(platform):
    return (studio_auth.effective_mode()=="local" and platform in SETTINGS and registry.policy(accounts.SLUG_BY_NAME[platform],"publish")
            and all(os.getenv(key) for key in SETTINGS[platform]))


def prepare_copy(result, spec):
    """Create editable platform copy from an already completed draft."""
    article = result.get("article", "").strip()
    if not article:
        return {}
    tokens = MarkdownIt("commonmark", {"html": False}).parse(article)
    title = spec["topic"]
    section = ""
    summaries = []
    for index, token in enumerate(tokens[:-1]):
        inline = tokens[index + 1]
        if inline.type != "inline":
            continue
        text = "".join(part.content for part in inline.children or [] if part.type in {"text", "code_inline"})
        text = " ".join(re.sub(r"\[S\d+\]", "", text).split())
        if token.type == "heading_open":
            section = text
            if token.tag == "h1" and text:
                title = text
            elif token.tag == "h2" and text.casefold() == "references":
                break
        if token.type == "paragraph_open" and len(text) >= 45:
            if not any(previous_section == section for previous_section, _ in summaries):
                summaries.append((section, text))

    existing = result.get("derivatives") or {}
    linkedin = existing.get("LinkedIn Post", "").strip()
    if not linkedin:
        preferred = {"executive summary", "summary"}
        summaries.sort(key=lambda entry: entry[0].casefold() not in preferred)
        excerpts = list(dict.fromkeys(shorten(text, width=230, placeholder="…") for _, text in summaries))[:4]
        intro = excerpts.pop(0) if excerpts else "Here’s a technical walkthrough of the topic."
        hook = "What should engineers know about "+shorten(title.rstrip(" .!?"), width=130, placeholder="…")+"?"
        parts = [hook, intro]
        if excerpts:
            parts.append("Practical takeaways\n" + "\n".join("• "+text for text in excerpts))
        parts.append("Which of these points would you explore further?")
        tags = "".join(re.findall(r"[A-Za-z0-9]+", spec.get("domain", "")))
        if tags:
            parts.append("#"+tags[:40]+" #SoftwareEngineering")
        linkedin = "\n\n".join(parts)
    def body_for(platform):
        if platform == "LinkedIn":
            return linkedin
        if platform in SOCIAL_LIMITS:
            candidate = existing.get("X Thread") if platform == "X" else linkedin
            limit = SOCIAL_LIMITS[platform]//2 if platform == "X" else SOCIAL_LIMITS[platform]
            plain = plain_post(candidate or linkedin)
            return shorten(plain, width=limit, placeholder="…") if len(plain) > limit else plain
        return existing.get(platform) or article
    return {platform: {"title": title[:240], "body": body_for(platform)} for platform in PLATFORMS}


def plain_post(body):
    body = visuals.IMAGE_REF.sub("", diagrams.IMAGE_REF.sub("", diagrams.clean_markdown(body)))
    tokens = MarkdownIt("commonmark", {"html":False}).parse(body)
    blocks = []
    for token in tokens:
        if token.type != "inline":
            continue
        parts = []
        link = ""
        for part in token.children or []:
            if part.type in {"text", "code_inline"}:
                parts.append(part.content)
            elif part.type in {"softbreak", "hardbreak"}:
                parts.append("\n")
            elif part.type == "link_open":
                href = part.attrGet("href") or ""
                link = href if href.startswith(("https://", "http://")) else ""
            elif part.type == "link_close":
                if link and (not parts or parts[-1] != link):
                    parts.append(" "+link)
                link = ""
        if (block := "".join(parts).strip()):
            blocks.append(block)
    return "\n\n".join(blocks)


def validate_copy(platform, body):
    if platform not in SOCIAL_LIMITS:
        return
    text = plain_post(body)
    length = sum(1 if ord(ch) <= 0x10ff else 2 for ch in text) if platform == "X" else len(text)
    if not text.strip() or length > SOCIAL_LIMITS[platform]:
        raise ValueError(f"{platform} needs a text post within {SOCIAL_LIMITS[platform]} characters.")


def selected_account(tenant, publication_id):
    with store.engine.connect() as connection:
        return connection.execute(select(accounts.BINDINGS.c.account_id).where(
            accounts.BINDINGS.c.tenant == tenant, accounts.BINDINGS.c.publication_id == publication_id)).scalar_one_or_none()


def check_article(connection, tenant, identifier, delivering=False):
    article = store.lock_article(connection, tenant, identifier)
    if (not article or (delivering and article["stage"] != "ready") or
            store.article_state(connection, tenant, identifier) in {"archived", "deleted"}):
        raise accounts.ConnectionError("Choose an active, completed article.")
    if delivering:
        from agents.educational_editorial import WorldClassEditorialAgent

        result = article["result"] or {}
        if section_diagrams.missing(result,article["input"].get("diagram_settings",{}),tenant,identifier):
            raise accounts.ConnectionError("Resolve missing section diagrams before delivery.")
        if not (result.get("humanization") or {}).get("completed"):
            raise accounts.ConnectionError("Complete humanization and editorial review before delivery.")
        review = result.get("review") or {}
        storytelling = review.get("storytelling_review")
        if storytelling is not None and (not storytelling["passed"] or storytelling["revision"] != result.get("revision", 0)):
            raise accounts.ConnectionError("Resolve the Indian storytelling findings and run the quality check before delivery.")
        publication = review.get("publication_review") or {}
        overall = publication.get("overall_experience")
        if (publication.get("revision") != result.get("revision", 0) or type(overall) not in (int, float)
                or not WorldClassEditorialAgent.PUBLISHING_THRESHOLD <= overall <= 100):
            raise accounts.ConnectionError("Run the quality check on this revision. Publishing requires an Overall Experience Score of at least 90.")
        if review.get("unknown_citations") or review.get("unsupported_claims"):
            raise accounts.ConnectionError("Resolve the outstanding citation and factual findings before delivery.")
    if delivering and (article["input"].get("writing") or {}).get("world_class_mode"):
        review = (article["result"] or {}).get("review", {})
        if not (review.get("quality_gate") or {}).get("passed"):
            raise accounts.ConnectionError("This article must pass the World Class quality check before delivery.")
        approval = connection.execute(select(checkpoints.c.payload).where(
            checkpoints.c.tenant == tenant, checkpoints.c.article_id == identifier,
            checkpoints.c.name == "editorial_review")).scalar_one_or_none()
        if not approval or approval["status"] != "approved":
            raise accounts.ConnectionError("An editor must approve this article before delivery.")


def claim_for_delivery(tenant, identifier, account_id=None, due_at=None):
    status = "scheduled" if due_at else "queued"
    with store.engine.begin() as connection:
        job_id = connection.execute(select(PUBLICATIONS.c.job_id).where(
            PUBLICATIONS.c.tenant == tenant, PUBLICATIONS.c.id == identifier)).scalar_one_or_none()
        if job_id is None:
            return False
        check_article(connection, tenant, job_id, delivering=True)
        row = connection.execute(update(PUBLICATIONS).where(
            PUBLICATIONS.c.tenant == tenant, PUBLICATIONS.c.id == identifier,
            PUBLICATIONS.c.status.in_(("draft","failed")),
        ).values(status=status,due_at=due_at,error=None).returning(PUBLICATIONS.c.job_id)).scalar_one_or_none()
        if row is None:
            return False
        bindings = accounts.BINDINGS
        bound = connection.execute(select(bindings.c.account_id).where(
            bindings.c.tenant == tenant, bindings.c.publication_id == identifier)).scalar_one_or_none()
        if account_id and bound and bound != account_id:
            raise accounts.ConnectionError("This publication is assigned to a different account.")
        if account_id and not bound:
            connection.execute(insert(bindings).values(publication_id=identifier,tenant=tenant,account_id=account_id))
        store.record(connection, tenant, row, f"publishing_{status}")
    return True


def list_publications(tenant):
    with store.engine.connect() as connection:
        columns = [column for column in PUBLICATIONS.c if column.name != "snapshot"]
        binding = accounts.BINDINGS
        jobs = store.jobs
        query = select(*columns, binding.c.account_id, jobs.c.input, PUBLICATIONS.c.snapshot).select_from(
            PUBLICATIONS.outerjoin(binding, (binding.c.publication_id == PUBLICATIONS.c.id) & (binding.c.tenant == PUBLICATIONS.c.tenant))
            .outerjoin(jobs, (jobs.c.id == PUBLICATIONS.c.job_id) & (jobs.c.tenant == PUBLICATIONS.c.tenant))
        ).where(PUBLICATIONS.c.tenant == tenant, (PUBLICATIONS.c.status == "published") | ~select(store.article_lifecycle.c.job_id).where(
            store.article_lifecycle.c.job_id == PUBLICATIONS.c.job_id, store.article_lifecycle.c.tenant == tenant,
            store.article_lifecycle.c.state.in_(("archived", "deleted"))).exists()).order_by(
            case((PUBLICATIONS.c.status == "published", 1), else_=0),
            PUBLICATIONS.c.published_at.desc().nulls_last(), PUBLICATIONS.c.id,
        ).limit(250)
        return [{**{key:value for key,value in row.items() if key not in {"input", "snapshot"}},
                 "title":row["snapshot"]["title"], "topic":(row["input"] or {}).get("topic"),
                 "metrics_supported":accounts.PROVIDERS[accounts.SLUG_BY_NAME[row["platform"]]].metrics}
                for row in connection.execute(query).mappings()]


def get_publication(tenant, publication_id):
    with store.engine.connect() as connection:
        query = select(PUBLICATIONS).where(PUBLICATIONS.c.tenant == tenant, PUBLICATIONS.c.id == publication_id)
        return connection.execute(query).mappings().first()


def create(tenant, job, platform, title, body, due_at, account_id=None, *, publish_now=False):
    publication_id = str(uuid4())
    status = "scheduled" if due_at else "draft"
    with store.engine.begin() as connection:
        check_article(connection, tenant, job, delivering=bool(due_at) or publish_now)
        connection.execute(insert(PUBLICATIONS).values(id=publication_id, tenant=tenant, job_id=job,
                           platform=platform, status=status, due_at=due_at, snapshot={"title": title, "body": body}))
        if account_id:
            connection.execute(insert(accounts.BINDINGS).values(publication_id=publication_id, tenant=tenant, account_id=account_id))
        store.record(connection, tenant, job, f"publishing_{status}")
    return publication_id


def update_status(tenant, publication_id, expected, status, **fields):
    with store.engine.begin() as connection:
        row = connection.execute(update(PUBLICATIONS).where(
            PUBLICATIONS.c.id == publication_id, PUBLICATIONS.c.tenant == tenant,
            PUBLICATIONS.c.status.in_(expected),
        ).values(status=status, **fields).returning(PUBLICATIONS.c.job_id)).scalar_one_or_none()
        if row:
            store.record(connection, tenant, row, f"publishing_{status}")
        return row is not None


class DiagramDeliveryError(ValueError):
    pass


def _public_image_base():
    base = (os.getenv("STUDIO_PUBLIC_MEDIA_BASE_URL") or os.getenv("STUDIO_PUBLIC_DIAGRAM_BASE_URL", "")).rstrip("/")
    parsed = urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.hostname in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise DiagramDeliveryError("Configure a public HTTPS media URL before publishing images to this platform.")
    return base


def _media_url(client, platform, credentials, headers, item, tenant, wpcom_base=None):
    filename = f"studio-{item['id']}.png"
    if platform == "WordPress":
        endpoint = wpcom_base or credentials[0].rstrip("/")+"/wp-json/wp/v2"
        auth = {"headers":headers} if wpcom_base else {"auth":tuple(credentials[1:])}
        response = client.post(endpoint+"/media", **auth,
                               files={"file": (filename, item["png"], "image/png")}, data={"alt_text": item["alt"]})
        response.raise_for_status()
        media = response.json()
        return media["source_url"], media.get("id")
    if platform == "Medium":
        response = client.post("https://api.medium.com/v1/images", headers=headers, files={"image": (filename, item["png"], "image/png")})
        response.raise_for_status()
        return response.json()["data"]["url"], None
    base = _public_image_base()
    if item.get("asset_type"):
        visuals.approve(item["id"], tenant)
        return f"{base}/api/public-media/{item['id']}.png", None
    diagrams.approve_asset(item["id"], tenant)
    return f"{base}/api/public-diagrams/{item['id']}.png", None


def _linkedin_image(client, owner, headers, item):
    response = client.post("https://api.linkedin.com/rest/images?action=initializeUpload", headers=headers,
                           json={"initializeUploadRequest": {"owner": owner}})
    response.raise_for_status()
    upload = response.json()["value"]
    parsed = urlsplit(upload["uploadUrl"])
    host = parsed.hostname or ""
    if parsed.scheme != "https" or parsed.username or parsed.password or not (host == "linkedin.com" or host.endswith((".linkedin.com", ".licdn.com"))):
        raise DiagramDeliveryError("LinkedIn returned an invalid image upload destination.")
    media = client.put(upload["uploadUrl"], headers={"Authorization": headers["Authorization"], "Content-Type": "image/png"}, content=item["png"])
    media.raise_for_status()
    return {"id": upload["image"], "altText": item["alt"][:120]}


def _asset_body(tenant, job_id, body, platform=None):
    body = diagrams.clean_markdown(body)
    job = store.get_job(tenant, job_id)
    record = (job or {}).get("result") or {}
    if record.get("article"):
        record = diagrams.public_result(tenant, job_id, record)
    owned = {}
    for detail in record.get("diagrams", []) if isinstance(record.get("diagrams"), list) else []:
        if (row := diagrams.lookup(detail["id"], tenant)) and row["job_id"] == job_id:
            owned[row["id"]] = row
    body = diagrams.IMAGE_REF.sub(lambda match: match[0] if match[3] in owned else diagrams.UNAVAILABLE, body)
    included = {match[3] for match in diagrams.IMAGE_REF.finditer(body)}
    for identifier, item in owned.items():
        if identifier not in included:
            body += "\n\n" + diagrams._markdown_image(diagrams.asset_details(item))
    media = {}
    for detail in record.get("media_assets", []):
        row = visuals.lookup(detail["asset_id"], tenant)
        if row and row["article_id"] == job_id:
            media[row["id"]] = row
    if platform == "LinkedIn":
        image = next((row for row in media.values() if row["asset_type"] == "linkedin_post"), None)
        if image:
            return visuals.IMAGE_REF.sub("", diagrams.IMAGE_REF.sub("", body)).strip(), {image["id"]: image}
    body = visuals.IMAGE_REF.sub(lambda match: match[0] if match[2] in media else diagrams.UNAVAILABLE, body)
    body_images = {match[2] for match in visuals.IMAGE_REF.finditer(body)}
    for row in media.values():
        kind = row["asset_type"]
        if row["id"] in body_images or (platform == "WordPress" and kind == "feature"):
            owned[row["id"]] = row
        if kind == "hero" and row["id"] not in body_images and platform in {"Medium", "Dev.to", "Hashnode"}:
            body = visuals.markdown_image(visuals.describe(row)) + "\n\n" + body
            owned[row["id"]] = row
    return body, owned


def deliver(platform, title, body, *, assets=None, tenant=None, connection=None):
    body = diagrams.clean_markdown(body)
    assets = assets or {}
    if platform not in SETTINGS:
        if not connection:
            raise accounts.ConnectionError("Connect an account to publish to this platform.")
        transport={"transport":registry.PinnedProviderTransport()} if platform=="Ghost" and registry.get("publish","ghost")[2] else {}
        with httpx.Client(timeout=25, follow_redirects=False, trust_env=False,**transport) as client:
            if platform == "Ghost":
                urls = {identifier: _media_url(client, platform, (), {}, item, tenant)[0] for identifier,item in assets.items()}
                body = diagrams.IMAGE_REF.sub(lambda match: f"![{match[1]}](<{urls[match[3]]}>)" if match[3] in urls else diagrams.UNAVAILABLE, body)
                body = visuals.IMAGE_REF.sub(lambda match: f"![{match[1]}](<{urls[match[2]]}>)" if match[2] in urls else diagrams.UNAVAILABLE, body)
            return platform_adapters.publish(client, platform, title, body if platform == "Ghost" else plain_post(body), connection)
    wpcom_base = None
    if connection is None:
        credentials = [os.environ[key] for key in SETTINGS[platform]]
    elif platform == "WordPress" and connection.get("blog_id"):
        blog = connection["blog_id"]
        if not re.fullmatch(r"\d{1,20}",blog):
            raise accounts.ConnectionError("Reconnect the WordPress.com site.")
        wpcom_base = f"https://public-api.wordpress.com/wp/v2/sites/{blog}"
        credentials = [connection["token"]]
    elif platform == "WordPress":
        credentials = [accounts._site(connection["site"]), connection["username"], connection["token"]]
    elif platform == "LinkedIn":
        credentials = [connection["token"], connection["identity"], accounts.linkedin_version()]
    elif platform == "Hashnode":
        credentials = [connection["token"], connection["publication"]]
    elif platform == "Medium":
        credentials = [connection["token"], connection["author"]]
    else:
        credentials = [connection["token"]]
    headers = {"Authorization": f"Bearer {credentials[0]}"}
    transport = {"transport":registry.PinnedProviderTransport()} if (
        platform=="WordPress" and connection and not wpcom_base and registry.get("publish","wordpress")[2]
    ) else {}
    with httpx.Client(timeout=25, follow_redirects=False, trust_env=connection is None,**transport) as client:
        if platform == "LinkedIn":
            headers.update({"LinkedIn-Version": credentials[2], "X-Restli-Protocol-Version": "2.0.0"})
            images = [_linkedin_image(client, credentials[1], headers, item) for item in assets.values()]
            payload = {
                "author": credentials[1], "commentary": plain_post(body), "visibility": "PUBLIC", "lifecycleState": "PUBLISHED",
                "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
                "isReshareDisabledByAuthor": False,
            }
            if images:
                payload["content"] = {"media": images[0]} if len(images) == 1 else {"multiImage": {"images": images}}
            response = client.post("https://api.linkedin.com/rest/posts", headers=headers, json=payload)
            response.raise_for_status()
            return response.headers["x-restli-id"]
        uploaded = {identifier: _media_url(client, platform, credentials, headers, item, tenant, wpcom_base) for identifier,item in assets.items()}
        body = diagrams.IMAGE_REF.sub(lambda match: f"![{match[1]}](<{uploaded[match[3]][0]}>)" if match[3] in uploaded else diagrams.UNAVAILABLE, body)
        body = visuals.IMAGE_REF.sub(lambda match: f"![{match[1]}](<{uploaded[match[2]][0]}>)" if match[2] in uploaded else diagrams.UNAVAILABLE, body)
        if platform == "Dev.to":
            response = client.post("https://dev.to/api/articles", headers={"api-key": credentials[0]},
                                   json={"article": {"title": title, "body_markdown": body, "published": True}})
            response.raise_for_status()
            record = response.json()
            return str(record.get("id") or record["url"])
        if platform == "Hashnode":
            response = client.post("https://gql.hashnode.com", headers=headers, json={
                "query": "mutation Publish($input: PublishPostInput!) { publishPost(input: $input) { post { url } } }",
                "variables": {"input": {"publicationId": credentials[1], "title": title, "contentMarkdown": body}},
            })
            response.raise_for_status()
            payload = response.json()
            if payload.get("errors") and not (payload.get("data") or {}).get("publishPost"):
                raise accounts.ConnectionError("Hashnode rejected the post. Verify publication permissions.")
            return payload["data"]["publishPost"]["post"]["url"]
        if platform == "WordPress":
            featured = next((uploaded[identifier][1] for identifier, item in assets.items() if item.get("asset_type") == "feature"), None)
            post = {"title": title, "content": MarkdownIt("commonmark", {"html": False}).render(body), "status": "publish"}
            if featured is not None:
                post["featured_media"] = featured
            endpoint = wpcom_base or credentials[0].rstrip("/")+"/wp-json/wp/v2"
            auth = {"headers":headers} if wpcom_base else {"auth":tuple(credentials[1:])}
            response = client.post(endpoint+"/posts",**auth,json=post)
            response.raise_for_status()
            return response.json()["link"]
        response = client.post(f"https://api.medium.com/v1/users/{credentials[1]}/posts", headers=headers,
                               json={"title": title, "contentFormat": "markdown", "content": body, "publishStatus": "public"})
        response.raise_for_status()
        return response.json()["data"]["url"]


def send(tenant, publication_id):
    with store.engine.begin() as connection:
        queued = connection.execute(select(PUBLICATIONS.c.job_id).where(PUBLICATIONS.c.id == publication_id,
            PUBLICATIONS.c.tenant == tenant, PUBLICATIONS.c.status == "queued")).scalar_one_or_none()
        if queued is None:
            return
        try:
            check_article(connection, tenant, queued, delivering=True)
        except accounts.ConnectionError as exc:
            connection.execute(update(PUBLICATIONS).where(PUBLICATIONS.c.id == publication_id,
                PUBLICATIONS.c.tenant == tenant, PUBLICATIONS.c.status == "queued").values(status="failed", error=str(exc)))
            return
    if not update_status(tenant, publication_id, ["queued"], "sending", error=None):
        return
    with store.engine.connect() as connection:
        query = select(PUBLICATIONS).where(PUBLICATIONS.c.id == publication_id, PUBLICATIONS.c.tenant == tenant)
        row = connection.execute(query).mappings().one()
    account_id = selected_account(tenant, publication_id)
    if not registry.flag("direct_publishing") or not registry.policy(accounts.SLUG_BY_NAME[row["platform"]],"publish"):
        update_status(tenant,publication_id,["sending"],"failed",error="Publishing is disabled by policy.")
        return
    if not studio_auth.may_publish(tenant) or (tenant!=os.getenv("STUDIO_TENANT","local") and not account_id):
        update_status(tenant, publication_id, ["sending"], "failed",
                      error="A connected account and an active Publisher role are required.")
        return
    try:
        connection = accounts.credentials_for(tenant, account_id, row["platform"]) if account_id else None
    except accounts.ConnectionError as exc:
        update_status(tenant, publication_id, ["sending"], "failed", error=str(exc))
        return
    except (httpx.HTTPError, KeyError, ValueError):
        update_status(tenant, publication_id, ["sending"], "failed", error="Could not authenticate with the platform. Retry or reauthorize the account.")
        return
    try:
        body, media = row["snapshot"]["body"], {}
        if row["platform"] not in SOCIAL_LIMITS or row["platform"] == "LinkedIn":
            body, media = _asset_body(tenant, row["job_id"], body, row["platform"])
        options = {"assets": media, "tenant": tenant} if media else {}
        if connection is not None:
            options["connection"] = connection
        remote = deliver(row["platform"], row["snapshot"]["title"], body, **options)
    except (DiagramDeliveryError, accounts.ConnectionError) as exc:
        update_status(tenant, publication_id, ["sending"], "failed", error=str(exc))
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if code == 401 and account_id:
            accounts.mark_expired(tenant, account_id)
        if 400 <= code < 500:
            update_status(tenant, publication_id, ["sending"], "failed", error=f"Platform rejected the request (HTTP {code}).")
        else:
            update_status(tenant, publication_id, ["sending"], "uncertain", error=f"Delivery unconfirmed (HTTP {code}). Check the platform before reposting.")
    except Exception:
        update_status(tenant, publication_id, ["sending"], "uncertain", error="Delivery unconfirmed. Check the platform before reposting.")
    else:
        update_status(tenant, publication_id, ["sending"], "published", remote_id=str(remote)[:400], published_at=store.now())


def publish_due():
    if not registry.flag("scheduling"):
        return
    with store.engine.connect() as connection:
        query = select(PUBLICATIONS.c.id, PUBLICATIONS.c.tenant).where(
            PUBLICATIONS.c.status == "scheduled", PUBLICATIONS.c.due_at <= store.now()).limit(20)
        due = connection.execute(query).all()
    for publication_id, tenant in due:
        if update_status(tenant, publication_id, ["scheduled"], "queued"):
            send(tenant, publication_id)


def recover_local_publications():
    with store.engine.begin() as connection:
        live = connection.execute(select(PUBLICATIONS.c.tenant, PUBLICATIONS.c.id)
                                  .where(PUBLICATIONS.c.status.in_(("queued","sending")))).all()
    for tenant, identifier in live:
        update_status(tenant, identifier, ["sending"], "uncertain", error="The worker stopped during delivery. Check the platform before retrying.")
        update_status(tenant, identifier, ["queued"], "failed", error="The worker stopped before delivery. Retry when ready.")


def fetch_metrics(tenant, publication_id):
    publication = get_publication(tenant, publication_id)
    if not publication or publication["status"] != "published":
        raise accounts.ConnectionError("Metrics are available after a post is published.")
    platform = publication["platform"]
    if not registry.flag("platform_analytics") or not registry.policy(accounts.SLUG_BY_NAME[platform],"analytics"):
        raise accounts.ConnectionError("Platform analytics are disabled.")
    if not accounts.PROVIDERS[accounts.SLUG_BY_NAME[platform]].metrics:
        raise accounts.ConnectionError("Enter analytics from the platform dashboard.")
    account_id = selected_account(tenant, publication_id)
    if account_id:
        credentials = accounts.credentials_for(tenant, account_id, platform)
    elif platform == "Dev.to" and configured(platform):
        credentials = {"token":os.environ["STUDIO_DEVTO_KEY"]}
    else:
        raise accounts.ConnectionError("Connect the account used for this publication.")
    remote = publication["remote_id"]
    if not remote or (platform == "Dev.to" and not remote.isdigit()):
        raise accounts.ConnectionError("This older publication needs manual analytics.")
    with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
        metrics = platform_adapters.collect_metrics(client, platform, remote, credentials)
    if not metrics:
        raise accounts.ConnectionError("The platform did not return any available metrics.")
    record_feedback(tenant, publication_id, metrics)
    return get_publication(tenant, publication_id)["feedback"]


def record_feedback(tenant, publication_id, metrics):
    with store.engine.begin() as connection:
        scope = (PUBLICATIONS.c.tenant == tenant) & (PUBLICATIONS.c.id == publication_id) & (PUBLICATIONS.c.status == "published")
        query = select(PUBLICATIONS.c.feedback).where(scope)
        if store.engine.dialect.name == "postgresql":
            query = query.with_for_update()
        else:
            connection.execute(update(PUBLICATIONS).where(scope).values(feedback=PUBLICATIONS.c.feedback))
        previous = connection.execute(query).first()
        if previous is None:
            return False
        metrics = {**(previous[0] or {}), **metrics}
        if metrics.get("impressions") and "clickthroughs" in metrics:
            metrics["ctr"] = round(100 * metrics["clickthroughs"] / metrics["impressions"], 2)
        statement = update(PUBLICATIONS).where(scope).values(feedback=metrics).returning(
            PUBLICATIONS.c.job_id, PUBLICATIONS.c.platform, PUBLICATIONS.c.snapshot, PUBLICATIONS.c.published_at)
        publication = connection.execute(statement).mappings().first()
        if publication:
            store.record(connection, tenant, publication["job_id"], "engagement_recorded")
    if not publication:
        return False
    entry = _observation(tenant, {**publication, "feedback": metrics})
    if entry:
        try:
            vectors.index_engagement(tenant, publication_id, entry)
        except (httpx.HTTPError, KeyError, ValueError):
            logging.exception("Could not index engagement for %s", publication_id)
    if vectors.URL:
        try:
            visuals.record_performance(tenant, publication["job_id"], publication["platform"], metrics)
        except (httpx.HTTPError, KeyError, ValueError):
            logging.exception("Could not update visual engagement for %s", publication_id)
    return True


def _observation(tenant, publication):
    job = store.get_job(tenant, publication["job_id"])
    if not job:
        return None
    snapshot = publication["snapshot"]
    lines = [line.strip() for line in snapshot["body"].splitlines() if line.strip()]
    metrics = publication["feedback"] or {}
    return {"topic": job["input"]["topic"], "profile": job["input"]["profile"],
            "title": snapshot["title"], "hook": next((line[:220] for line in lines if not line.startswith("# ")), ""),
            "platform": publication["platform"], "published_at": publication["published_at"].isoformat(),
            "metrics": publication["feedback"], "engagement":sum(metrics.get(key,0) for key in ("likes","comments","shares"))}


def learning_context(tenant):
    with store.engine.connect() as connection:
        query = select(PUBLICATIONS).where(PUBLICATIONS.c.tenant == tenant, PUBLICATIONS.c.status == "published").order_by(PUBLICATIONS.c.published_at.desc()).limit(100)
        rows = connection.execute(query).mappings().all()
    observations = [entry for row in rows if row["feedback"] and (entry := _observation(tenant, row))]
    def response_rate(row):
        metrics = row["metrics"]
        return sum(metrics.get(key, 0) for key in ("likes", "shares", "comments", "clickthroughs")) / max(
            100, metrics.get("views", metrics.get("impressions", 0)))
    return sorted(observations, key=response_rate, reverse=True)[:5]
