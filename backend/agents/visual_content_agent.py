import hashlib
import logging
import math
import os
import re
from dataclasses import asdict, dataclass, replace
from html import escape
from io import BytesIO
from textwrap import shorten, wrap
from uuid import NAMESPACE_URL, uuid5

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import Boolean, Column, DateTime, LargeBinary, String, Table, Text, insert, select, update

import store
import vectors


MEDIA = Table(
    "media_assets", store.schema,
    Column("id", String(36), primary_key=True),
    Column("tenant", String(64), nullable=False, index=True),
    Column("article_id", String(36), nullable=False, index=True),
    Column("asset_type", String(40), nullable=False),
    Column("platform", String(24)),
    Column("prompt", Text, nullable=False),
    Column("title", String(180), nullable=False),
    Column("alt", Text, nullable=False),
    Column("caption", Text, nullable=False),
    Column("description", Text, nullable=False),
    Column("theme", String(140), nullable=False),
    Column("svg", LargeBinary, nullable=False),
    Column("png", LargeBinary, nullable=False),
    Column("thumbnail", LargeBinary, nullable=False),
    Column("approved", Boolean, nullable=False, default=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
IMAGE_REF = re.compile(r"!\[([^\n]*?)\]\(<?/api/studio/media/([0-9a-f-]{36})/(?:svg|png)>?\)")
PLATFORMS = {"LinkedIn": (1200, 1200), "Medium": (1600, 900), "Hashnode": (1600, 840),
             "Dev.to": (1600, 680), "WordPress": (1600, 900)}


def clean(value, limit):
    plain = re.sub(r"\[S\d+\]", "", str(value))
    plain = re.sub(r"[\[\]\\<>*#_]+", "", plain)
    plain = re.sub(r"\s+([.,;:!?])", r"\1", plain)
    return shorten(" ".join(plain.split()), width=limit, placeholder="…")


@dataclass(frozen=True)
class BrandingProfile:
    primary: str = "#70dfd2"
    secondary: str = "#88a9fc"
    theme: str = "dark"
    typography: str = "sans"
    visual_style: str = "editorial"

    @classmethod
    def configured(cls):
        def choice(name, default, allowed):
            value = os.getenv("STUDIO_BRAND_" + name, default).lower()
            return value if value in allowed else default

        def color(name, default):
            value = os.getenv("STUDIO_BRAND_" + name, default)
            return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else default

        theme = choice("THEME", "dark", {"dark", "light"})
        return cls(color("PRIMARY", "#70dfd2" if theme == "dark" else "#086e68"),
                   color("SECONDARY", "#88a9fc" if theme == "dark" else "#284d9a"), theme,
                   choice("TYPOGRAPHY", "sans", {"sans", "mono", "serif"}),
                   choice("STYLE", "editorial", {"editorial", "blueprint", "minimal"}))

    @property
    def signature(self):
        return f"{self.theme}/{self.visual_style}/{self.typography}/{self.primary}/{self.secondary}"

    @property
    def palette(self):
        background, panel, ink, muted = ("#10192b", "#1c2b41", "#f0f5ff", "#aebed3") if self.theme == "dark" else (
            "#f4f7fc", "#e4ebf6", "#152638", "#41556c")
        return {"background": background, "panel": panel, "ink": ink, "muted": muted,
                "primary": self.primary, "secondary": self.secondary}

    @property
    def family(self):
        return {"sans": "sans-serif", "mono": "monospace", "serif": "serif"}[self.typography]


@dataclass(frozen=True)
class VisualBrief:
    asset_type: str
    title: str
    caption: str
    concepts: tuple[str, ...]
    category: str
    prompt: str
    section: str | None = None
    platform: str | None = None
    slide: int | None = None
    connections: tuple[tuple[str, str], ...] = ()

    @property
    def alt(self):
        concepts = ", ".join(self.concepts)
        return f"{self.title}. {self.caption}" if self.slide else f"{self.title}. Illustration of {concepts}."


class ImagePromptGenerator:
    categories = (
        (r"\brag\b|retrieval.augmented|vector search|semantic search", "Retrieval and ranking"),
        (r"\bmcp\b|model context protocol", "Tool and context exchange"),
        (r"\bagents?\b|agentic", "Agent orchestration"),
        (r"azure|serverless|cloud", "Cloud service topology"),
        (r"kubernetes|container", "Cluster and deployment"),
        (r"react|frontend|next\.?js", "Components and state"),
        (r"microservice|event.driven|outbox|message broker", "Events and service boundaries"),
        (r"\.net\b|asp\.net|c#", "Application layers"),
    )

    def __init__(self, topic, domain, synthesis, brand):
        self.topic = clean(topic, 140)
        self.domain = clean(domain, 50)
        self.brand = brand
        self.category = next((category for pattern, category in self.categories
                              if re.search(pattern, f"{topic} {domain}", re.I)), "Technical design")
        concepts = []
        for key in ("concepts", "keywords", "patterns"):
            values = synthesis.get(key)
            for value in values if isinstance(values, list) else []:
                if isinstance(value, dict):
                    value = value.get("name") or value.get("concept") or value.get("term")
                if isinstance(value, str) and (label := clean(value, 42)) and label not in concepts:
                    concepts.append(label)
        self.concepts = tuple(concepts)
        relationships = synthesis.get("relationships")
        self.connections = tuple(
            (clean(item["from"], 35), clean(item["to"], 35))
            for item in (relationships if isinstance(relationships, list) else [])
            if isinstance(item, dict) and all(isinstance(item.get(key), str) and item[key].strip() for key in ("from", "to"))
            and item["from"] != item["to"]
        )

    def brief(self, asset_type, title, caption, *, section=None, platform=None, slide=None, offset=0):
        title, caption = clean(title, 146), clean(caption, 170)
        concepts = self.concepts[offset:offset + 3] or self.concepts[:3] or (clean(section or self.topic, 64), self.domain)
        prompt = (f"Create a {self.brand.visual_style} {asset_type.replace('_', ' ')} for technical practitioners about "
                  f"{self.topic}. Focus on {section or title} and {', '.join(concepts)}. Use {self.category.lower()} motifs, "
                  f"{self.brand.theme} theme, {self.brand.primary} and {self.brand.secondary}, and {self.brand.typography} typography. "
                  "Use clean geometric forms and intentional typesetting. Avoid stock photography, logos and invented technical relationships.")
        connections = self.connections[offset:offset + 2] if asset_type in {"architecture", "workflow"} else ()
        if connections:
            concepts = tuple(dict.fromkeys(concept for relationship in connections for concept in relationship))
            prompt += " Depict these sourced relationships: " + "; ".join(f"{a} to {b}" for a, b in connections) + "."
        return VisualBrief(asset_type, title, caption, concepts, self.category, prompt, section, platform, slide, connections)


def cadence(length):
    if length < 1500:
        return 0, 0
    if length <= 3000:
        return 2, 0
    if length <= 5000:
        return 3, 1
    return 4, 2


def _sentence(body, fallback):
    for line in body.splitlines():
        line = re.sub(r"\[S\d+\]", "", line.strip())
        if line and line[0].isalnum():
            return clean(re.split(r"(?<=[.!?])\s+", line, maxsplit=1)[0], 155)
    return fallback


class VisualContentAgent:
    def __init__(self, state, outline, sections):
        self.state, self.outline, self.sections = state, outline, sections
        saved_brand = state["manager"].once("visual_brand", lambda: asdict(BrandingProfile.configured()))
        self.brand = BrandingProfile(**saved_brand)
        self.spec = state["spec"]
        self.prompts = ImagePromptGenerator(outline["title"], self.spec["domain"], state["synthesis"], self.brand)

    def plan(self):
        brief = self.prompts.brief
        title = self.outline["title"]
        overview = self.outline["executive_summary"] or f"A technical guide to {self.spec['topic']}."
        yield brief("hero", title, overview)
        supporting, architecture = cadence(self.spec["length"])
        headings = [section["section_name"] for section in self.sections]
        if not architecture and any(re.search(r"\barchitecture\b", heading, re.I) for heading in headings):
            architecture = 1
        positions = sorted(range(len(headings)), key=lambda i: (
            not bool(re.search(r"\barchitecture\b", headings[i], re.I)),
            not self.sections[i]["plan"]["required_diagrams"],
            not bool(re.search(r"architecture|design|workflow|implementation", headings[i], re.I))))
        for index, position in enumerate(positions[:architecture]):
            heading = headings[position]
            yield brief("architecture", heading, f"Architecture illustration for {heading.lower()}.", section=heading, offset=index)
        options = [i for i in range(len(headings)) if i not in positions[:architecture]] or list(range(len(headings)))
        for index in range(supporting):
            position = options[min(len(options)-1, index * len(options) // supporting)]
            heading = headings[position]
            kind = ("technical_illustration", "concept", "workflow", "technical_illustration")[index]
            yield brief(kind, heading, _sentence(self.sections[position]["draft"][0]["body"], heading),
                        section=heading, offset=index)
        if self.spec.get("thought_leadership_id") or self.spec.get("thought_leadership_type"):
            for index, (kind, label) in enumerate((("future_trend", "Future trends"), ("technology_radar", "Technology radar"),
                                                  ("prediction", "Scenarios to evaluate"), ("industry_shift", "Industry shifts"),
                                                  ("executive_summary", "Executive summary"))):
                section = next((h for h in headings if re.search(r"future|trend|forecast|trade.off", h, re.I)), headings[-1])
                position = headings.index(section) if index < 3 else (len(headings)//2 if index == 3 else 0)
                note = _sentence(self.sections[position]["draft"][0]["body"], overview)
                yield brief(kind, label, overview if index == 4 else note, section=headings[position], offset=index)
        for platform in PLATFORMS:
            kind = {"LinkedIn": "linkedin_post", "WordPress": "feature", "Dev.to": "cover"}.get(platform, "social_thumbnail")
            yield brief(kind, title, overview, platform=platform)
        if self.spec["length"] > 5000 or "LinkedIn Carousel" in self.spec["channels"]:
            roles = ("Hook", "Problem", "Architecture", "Solution", "Implementation", "Takeaways", "Call to action")
            for index, label in enumerate(roles, 1):
                section_index = (positions[0] if index == 3 else min(len(headings)-1, (index-2) * len(headings) // 5))
                section = self.sections[section_index]
                name = section["section_name"]
                caption = _sentence(section["draft"][0]["body"], name)
                slide_title = title if index == 1 else name
                if index == 7:
                    slide_title, caption = "Apply the takeaway", f"Which trade-off would you test first when applying {self.spec['topic']}?"
                yield brief("carousel", slide_title, caption if index != 1 else overview, platform="LinkedIn",
                            slide=index, section=label, offset=(index-1) % 3)

    def generate(self):
        return self.generate_briefs(self.plan())

    def generate_briefs(self, briefs, namespace=None):
        tenant, article_id = self.state["tenant"], self.state["job_id"]
        assets = []
        for index, brief in enumerate(briefs):
            identifier = (self.asset_id(tenant, article_id, index) if namespace is None else
                          str(uuid5(NAMESPACE_URL, f"{tenant}:{article_id}:copilot:{namespace}:{index}")))
            row = lookup(identifier, tenant)
            if row is None:
                svg, png, thumbnail = render(brief, self.brand)
                row = {"id": identifier, "tenant": tenant, "article_id": article_id, "asset_type": brief.asset_type,
                       "platform": brief.platform, "title": brief.title, "prompt": brief.prompt, "alt": brief.alt,
                       "caption": brief.caption, "description": f"{brief.category}. {brief.caption}",
                       "svg": svg, "png": png, "thumbnail": thumbnail, "theme": self.brand.signature, "created_at": store.now()}
                with store.engine.begin() as connection:
                    connection.execute(insert(MEDIA).values(**row))
            details = describe(row)
            assets.append({**details, "section": brief.section, "slide": brief.slide, "theme": self.brand.signature})
        if namespace is None:
            index_assets(tenant, self.spec["topic"], assets, self.brand.signature)
        return assets

    def asset_id(self, tenant, article, position):
        return str(uuid5(NAMESPACE_URL, f"{tenant}:{article}:visual:{position}"))


class VisualStoryboardAgent(VisualContentAgent):
    """Assign a visual purpose and placement using the article's saved brand."""

    def __init__(self, state, outline, sections, cues):
        super().__init__(state, outline, sections)
        self.cues = cues

    def asset_id(self, tenant, article, position):
        return str(uuid5(NAMESPACE_URL, f"{tenant}:{article}:reader-storyboard:{position}"))

    def additions(self, instruction, existing, namespace):
        """Generate only the visuals requested for an editorial proposal."""
        text = instruction.casefold()
        requested = [kind for terms, kind in (
            (("hero", "cover"), "hero"), (("supporting", "illustration"), "technical_illustration"),
            (("process", "workflow"), "workflow"), (("architecture",), "architecture"),
            (("summary", "recap", "takeaways"), "summary_graphic"),
        ) if any(term in text for term in terms)]
        if not requested:
            requested = (["hero"] if "hero" not in existing else []) + ["technical_illustration", "workflow"]
            if "summary_graphic" not in existing:
                requested.append("summary_graphic")
        briefs = []
        for index, kind in enumerate(requested):
            section = self.sections[min(index, len(self.sections)-1)]
            title = section["section_name"]
            if kind in {"architecture", "workflow"}:
                needle = r"architecture|system design" if kind == "architecture" else r"process|workflow|implementation"
                section = next((item for item in self.sections if re.search(needle, item["section_name"], re.I)), section)
                title = section["section_name"]
            if kind == "summary_graphic":
                section = self.sections[-1]
                title = "Key takeaways"
            caption = _sentence(section["draft"][0]["body"], self.outline["title"])
            brief = self.prompts.brief(kind, self.outline["title"] if kind == "hero" else title, caption,
                                       section=None if kind == "hero" else section["section_name"], offset=index)
            briefs.append(brief)
        # Index canonical images only after generation through the normal article pipeline.
        return self.generate_briefs(briefs, namespace=namespace)

    def plan(self):
        planned = list(super().plan())
        yield planned[0]
        headings = [section["section_name"] for section in self.sections]
        support = [brief for brief in planned[1:] if brief.section and not brief.platform]
        if not any(item.asset_type in {"technical_illustration", "workflow", "concept"} for item in support):
            position = next((i for i, section in enumerate(self.sections[:-1])
                             if not section["plan"]["required_diagrams"]), 0)
            section = self.sections[position]
            title = section["section_name"]
            yield self.prompts.brief("technical_illustration", title,
                                     _sentence(section["draft"][0]["body"], title), section=title)
        yield from support
        insights = tuple(clean(note["key insight"], 74) for note in self.cues.values() if note.get("key insight"))
        conclusion = self.sections[-1]
        recap = _sentence(conclusion["draft"][-1]["body"], headings[-1])
        summary = self.prompts.brief("summary_graphic", "Key takeaways", recap, section=headings[-1])
        yield replace(summary, concepts=insights[-3:] or summary.concepts)
        yield from (brief for brief in planned[1:] if brief.platform)


def lookup(identifier, tenant=None, *, public=False):
    query = select(MEDIA).where(MEDIA.c.id == identifier)
    if public:
        query = query.where(MEDIA.c.approved.is_(True))
    else:
        query = query.where(MEDIA.c.tenant == tenant)
    with store.engine.connect() as connection:
        return connection.execute(query).mappings().first()


def approve(identifier, tenant):
    with store.engine.begin() as connection:
        connection.execute(update(MEDIA).where(MEDIA.c.id == identifier, MEDIA.c.tenant == tenant).values(approved=True))


def describe(row):
    base = f"/api/studio/media/{row['id']}"
    return {"asset_id": row["id"], "article_id": row["article_id"], "asset_type": row["asset_type"], "platform": row["platform"],
            "title": row["title"], "image_url": f"{base}/svg", "png_url": f"{base}/png", "thumbnail_url": f"{base}/thumbnail",
            "alt_text": row["alt"], "caption": row["caption"], "description": row["description"],
            "created_at": row["created_at"].isoformat()}


def markdown_image(asset):
    return f"![{asset['alt_text']}]({asset['image_url']})"


def inject(article, assets):
    hero = next((item for item in assets if item["asset_type"] == "hero"), None)
    by_section = {}
    for asset in assets:
        if asset.get("section") and not asset["platform"] and asset["asset_type"] != "summary_graphic":
            by_section.setdefault(asset["section"], []).append(markdown_image(asset))
    lines = article.split("\n")
    if hero and lines and lines[0].startswith("# "):
        lines[1:1] = ["", markdown_image(hero)]
    fence = None
    for index in range(len(lines)):
        line = lines[index]
        if marker := re.match(r"^\s*(\x60{3,}|~{3,})", line):
            token = marker[1]
            if not fence:
                fence = token
            elif token.startswith(fence) and line.strip() == token:
                fence = None
        if not fence and line.startswith("## ") and (images := by_section.pop(line[3:], None)):
            insert_at = index + 1
            while insert_at < len(lines) and not lines[insert_at].strip():
                insert_at += 1
            # Let the opening prose establish context before the supporting figure.
            while insert_at < len(lines) and lines[insert_at].strip() and not re.match(r"^\s*(?:[#>`~]|!\[)", lines[insert_at]):
                insert_at += 1
            if insert_at > index + 1:
                lines[insert_at-1] += "\n\n" + "\n\n".join(images)
            else:
                lines[index] += "\n\n" + "\n\n".join(images)
    article = "\n".join(lines)
    if summary := next((item for item in assets if item["asset_type"] == "summary_graphic"), None):
        main, divider, sources = article.partition("\n## References")
        article = main.rstrip() + "\n\n" + markdown_image(summary) + "\n" + (divider + sources if divider else "")
    return article


def index_assets(tenant, topic, assets, theme, score=0):
    if not vectors.URL or not assets:
        return
    try:
        texts = [f"{topic} {item['title']} {item['caption']} {item['asset_type']} {theme}" for item in assets]
        embeddings = vectors._embed(texts)
        path = vectors._collection("visual_assets", len(embeddings[0]))
        points = [{"id": item["asset_id"], "vector": {"dense": embedding}, "payload": {
            "tenant": tenant, "article_id": item["article_id"], "topic": topic, "asset_type": item["asset_type"],
            "visual_theme": theme, "performance_score": score, "created_at": item["created_at"],
        }} for item, embedding in zip(assets, embeddings, strict=True)]
        vectors._qdrant("PUT", path + "/points?wait=true", {"points": points})
    except Exception:
        logging.exception("Visual indexing failed for %s", assets[0]["article_id"])


def search(tenant, query, asset_type=None):
    if not vectors.URL:
        return []
    embedding, = vectors._embed([query])
    path = vectors._collection("visual_assets", len(embedding))
    filters = [{"key": "tenant", "match": {"value": tenant}}]
    if asset_type:
        filters.append({"key": "asset_type", "match": {"value": asset_type}})
    result = vectors._qdrant("POST", path + "/points/query", {
        "using": "dense", "query": embedding, "limit": 12, "filter": {"must": filters}, "with_payload": True,
    })
    return [{**describe(row), "performance_score": item["payload"]["performance_score"]}
            for item in result["points"] if (row := lookup(str(item["id"]), tenant))]


def record_performance(tenant, article_id, platform, metrics):
    views = max(metrics.get("views", 0), 1)
    rate = round(100 * sum(metrics.get(key, 0) for key in ("likes", "comments", "shares", "clickthroughs")) / views, 2)
    with store.engine.connect() as connection:
        rows = connection.execute(select(MEDIA.c.id, MEDIA.c.platform).where(
            MEDIA.c.tenant == tenant, MEDIA.c.article_id == article_id, MEDIA.c.asset_type != "carousel")).all()
    identifiers = [identifier for identifier, target in rows if target == platform or (target is None and platform != "LinkedIn")]
    if not identifiers:
        return
    vector, = vectors._embed([platform])
    path = vectors._collection("visual_assets", len(vector))
    vectors._qdrant("POST", path + "/points/payload?wait=true", {
        "payload": {"performance_score": rate}, "points": identifiers,
    })


class Canvas:
    def __init__(self, width, height, background):
        self.raster = Image.new("RGB", (width, height), background)
        self.draw = ImageDraw.Draw(self.raster)
        self.svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
                    f'<rect width="{width}" height="{height}" fill="{background}"/>']

    def rect(self, x, y, width, height, color, radius):
        self.draw.rounded_rectangle((x, y, x+width, y+height), radius=radius, fill=color)
        self.svg.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" fill="{color}"/>')

    def line(self, points, color, width=2):
        self.draw.line(points, fill=color, width=width, joint="curve")
        coords = " ".join(f"{x},{y}" for x, y in points)
        self.svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"/>')

    def circle(self, x, y, radius, color, fill=False, width=2):
        self.draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=color if fill else None, outline=color, width=width)
        self.svg.append(f'<circle cx="{x}" cy="{y}" r="{radius}" fill="{color if fill else "none"}" stroke="{color}" stroke-width="{width}"/>')

    def text(self, x, y, text, size, color, width, family, max_lines=3):
        font_names = {"sans-serif": ("segoeui.ttf", "DejaVuSans.ttf"), "serif": ("georgia.ttf", "DejaVuSerif.ttf"),
                      "monospace": ("consola.ttf", "DejaVuSansMono.ttf")}
        for name in font_names[family]:
            try:
                font = ImageFont.truetype(name, size=size)
                break
            except OSError:
                continue
        else:
            font = ImageFont.load_default(size=size)
        char_width = max(1, font.getlength("ABCDEFGHIJKLMNOPQRSTUVWXYZ") / 26)
        lines = wrap(text, width=max(8, int(width / char_width)), max_lines=max_lines, placeholder="…")
        for line in lines:
            self.draw.text((x, y), line, font=font, fill=color, anchor="lt")
            self.svg.append(f'<text x="{x}" y="{y+size}" font-family="{family}" font-size="{size}" fill="{color}">{escape(line)}</text>')
            y += int(size * 1.28)
        return y

    def export(self):
        png, thumb = BytesIO(), BytesIO()
        self.raster.save(png, format="PNG", optimize=True)
        self.raster.thumbnail((480, 270))
        self.raster.save(thumb, format="PNG", optimize=True)
        return ("".join(self.svg) + "</svg>").encode(), png.getvalue(), thumb.getvalue()


def render(brief, brand):
    width, height = (1080, 1350) if brief.slide else PLATFORMS.get(brief.platform, (1600, 900))
    background, panel, ink, muted = (brand.palette[key] for key in ("background", "panel", "ink", "muted"))
    c = Canvas(width, height, background)
    margin = width // 16
    family = brand.family
    stacked = bool(brief.slide)
    text_width = width-2*margin if stacked else int(width*.39)
    diagram_x = margin if stacked else width//2
    diagram_y = 610 if stacked else int(height*.16)
    diagram_w = width-2*margin if stacked else width-diagram_x-margin
    diagram_h = height-diagram_y-margin
    family_label = brief.section if stacked else brief.category
    c.rect(margin, int(height*.115), 72, 8, brand.primary, 4)
    y = c.text(margin, int(height*.17), family_label.upper(), 24, muted, text_width, family, 1)
    size = 64 if stacked else 56
    y = c.text(margin, y+30, brief.title, size, ink, text_width, family, 3)
    if brief.slide or brief.asset_type not in {"hero", "cover", "feature", "social_thumbnail", "linkedin_post"}:
        c.text(margin, y+30, brief.caption, 25, muted, text_width, family, 4)
    c.rect(diagram_x, diagram_y, diagram_w, diagram_h, panel, 30)
    seed = int.from_bytes(hashlib.blake2s(brief.prompt.encode(), digest_size=2).digest(), "big")
    radar = brief.asset_type in {"technology_radar", "future_trend", "prediction"} or (
        brief.asset_type in {"hero", "social_thumbnail", "feature", "cover", "linkedin_post"} and seed % 2 == 0)
    cx, cy = diagram_x+diagram_w//2, diagram_y+diagram_h//2
    radius = min(diagram_w, diagram_h)//3
    primary, secondary = brand.primary, brand.secondary
    if brand.visual_style == "blueprint":
        for x in range(diagram_x+30, diagram_x+diagram_w-25, 42):
            c.line([(x, diagram_y+25), (x, diagram_y+diagram_h-25)], muted, 1)
    if radar:
        cy -= diagram_h//13
        for step in (1, 2, 3):
            c.circle(cx, cy, radius*step//3, secondary, width=2)
        c.line([(cx-radius, cy), (cx+radius, cy)], secondary)
        c.line([(cx, cy-radius), (cx, cy+radius)], secondary)
        for index in range(5):
            angle = (seed % 181 + index*64) * math.pi/180
            distance = radius * (.36 + index * .125)
            c.circle(round(cx+math.cos(angle)*distance), round(cy+math.sin(angle)*distance),
                     10 if index % 2 else 15, primary, True)
        if brief.asset_type == "technology_radar":
            c.text(diagram_x+36, diagram_y+25, "Illustrative view", 22, ink, diagram_w-72, family, 1)
        c.text(diagram_x+36, diagram_y+diagram_h-76, " · ".join(brief.concepts), 22, ink, diagram_w-72, family, 2)
    elif brief.connections:
        margin_x = diagram_w//12
        node_width = (diagram_w-3*margin_x)//2
        left = diagram_x+margin_x
        right = diagram_x+diagram_w-margin_x-node_width
        for index, (start, end) in enumerate(brief.connections, 1):
            row_y = diagram_y+diagram_h*index//(len(brief.connections)+1)
            c.rect(left, row_y-57, node_width, 114, background, 16)
            c.rect(right, row_y-57, node_width, 114, background, 16)
            c.line([(left+node_width, row_y), (right-8, row_y)], primary, 4)
            c.line([(right-17, row_y-8), (right-8, row_y), (right-17, row_y+8)], primary, 4)
            c.text(left+16, row_y-27, start, 23, ink, node_width-32, family, 2)
            c.text(right+16, row_y-27, end, 23, ink, node_width-32, family, 2)
    else:
        labels = brief.concepts[:3]
        ys = [diagram_y+diagram_h*(index+1)//(len(labels)+1) for index in range(len(labels))]
        left, right = diagram_x+diagram_w//7, diagram_x+diagram_w*6//7
        c.line([(left+20, ys[0]), (left+20, ys[-1])], secondary, 4)
        for index, (label, yy) in enumerate(zip(labels, ys, strict=True)):
            c.rect(left, yy-38, right-left, 76, background, 15)
            c.circle(left+20, yy, 8, primary if index % 2 == 0 else secondary, True)
            c.text(left+43, yy-20 if brief.asset_type == "summary_graphic" else yy-13, label, 24, ink,
                   right-left-60, family, 2 if brief.asset_type == "summary_graphic" else 1)
        if brand.visual_style != "minimal":
            c.line([(right-35, diagram_y+25), (right, diagram_y+25), (right, diagram_y+60)], secondary, 3)
    if brief.slide:
        c.text(margin, height-42, f"{brief.slide:02d} / 07", 20, muted, 135, family, 1)
    return c.export()
