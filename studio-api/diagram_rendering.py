from html import escape
from io import BytesIO
import json
import math
import re
from textwrap import wrap
from uuid import NAMESPACE_URL, uuid5

from markdown_it import MarkdownIt
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import Boolean, Column, LargeBinary, String, Table, Text, insert, select, update
from sqlalchemy.exc import IntegrityError

import architecture_formats as formats
import store


UNAVAILABLE = "Diagram temporarily unavailable"
MARKER = "<!-- studio-diagram -->"
MAX_DIAGRAMS = 6
ASSET_PATH = r"/api/studio/diagrams/([0-9a-f-]{36})/(?:svg|png)"
IMAGE_REF = re.compile(r"!\[([^\n]*)\]\((" + ASSET_PATH + r")\)")
DIAGRAM_LANGS = {"drawio", "mxgraph", "mermaid", "plantuml", "puml", "uml", "excalidraw", "diagram", "diagram-json", "graphviz", "dot", "d2", "svgbob", "vega", "vega-lite"}
SOURCE_START = re.compile(r"^\s*(?:<(?:mxfile|mxGraphModel)\b|@start\w+|(?:graph|flowchart)\s+(?:TD|TB|BT|LR|RL)\b|(?:sequenceDiagram|classDiagram|stateDiagram(?:-v2)?|erDiagram|gantt|journey|mindmap|timeline|block-beta|architecture-beta|gitGraph|packet-beta|sankey-beta|xychart-beta|C4Context)\b|(?:strict\s+)?digraph\b|mermaid\.(?:initialize|render|run)\b|import\s+mermaid\b|[\w.-]+\s+(?:-->|==>|->)\s+[\w.-]+\s*(?:\n|$))", re.I)
HTML_DIAGRAM = re.compile(r"\bclass\s*=\s*[\"'][^\"']*\b(?:mermaid|plantuml|excalidraw)\b", re.I)
MD = MarkdownIt("commonmark")
assets = Table("studio_diagram_assets", store.schema,
    Column("id", String(36), primary_key=True), Column("tenant", String(64), nullable=False, index=True),
    Column("job_id", String(36), nullable=False, index=True), Column("diagram_type", String(32), nullable=False),
    Column("title", String(160), nullable=False), Column("alt", String(480), nullable=False),
    Column("svg", LargeBinary, nullable=False), Column("png", LargeBinary, nullable=False),
    Column("source", Text, nullable=False), Column("public", Boolean, nullable=False, default=False))


def plain(value, size):
    return " ".join(str(value or "").split())[:size]


def _json_source(text):
    if not text.lstrip().startswith(("{", "[")):
        return False
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return bool(re.search(r'"(?:type"\s*:\s*"excalidraw|diagram_(?:source|code)"|excalidraw"|mermaid"|plantuml")', text, re.I)
                    or re.search(r'"(?:nodes|elements)"\s*:', text) and re.search(r'"(?:edges|appState|files)"\s*:', text))
    if not isinstance(data, dict):
        return isinstance(data, list) and any(isinstance(item, dict) and item.get("type") in {"arrow", "rectangle", "diamond"} for item in data)
    return (data.get("type") == "excalidraw" or {"nodes", "edges"} <= data.keys() or {"elements", "appState"} <= data.keys()
            or {"mermaid", "plantuml", "excalidraw", "diagram_source", "diagram_code"} & data.keys())


def transform_source(markdown, replace):
    """Replace diagram syntax using Markdown block boundaries, including unfenced legacy blocks."""
    lines = markdown.splitlines(keepends=True)
    spans = []
    opaque = set()
    for token in MD.parse(markdown):
        if not token.map or token.type not in {"fence", "code_block", "html_block"}:
            continue
        start, end = token.map
        opaque.update(range(start, end))
        language = token.info.split()[0].casefold() if token.info.strip() else ""
        body = token.content.strip()
        stripped = re.sub(r"^\s*(?:<(?:pre|code|script)\b[^>]*>\s*)+", "", body, flags=re.I) if token.type == "html_block" else body
        if re.search(r"<(?:mxGraphModel|mxfile)\b", body, re.I) or language in DIAGRAM_LANGS or SOURCE_START.match(stripped) or HTML_DIAGRAM.search(body) or _json_source(body):
            spans.append((start, end, body))
    index = 0
    while index < len(lines):
        if index in opaque or not (SOURCE_START.match(lines[index]) or HTML_DIAGRAM.search(lines[index]) or lines[index].lstrip().startswith(("{", "["))):
            index += 1
            continue
        end = index + 1
        while end < len(lines) and end not in opaque and not re.match(r"^\s*#{1,6}\s", lines[end]) and lines[end].strip():
            end += 1
        body = "".join(lines[index:end]).strip()
        if SOURCE_START.match(body) or HTML_DIAGRAM.search(body) or _json_source(body):
            spans.append((index, end, body))
            index = end
        else:
            index += 1
    cursor = 0
    parts = []
    for start, end, source in sorted(spans):
        parts.extend(lines[cursor:start])
        parts.append("\n\n" + replace(source) + "\n\n")
        cursor = end
    parts.extend(lines[cursor:])
    return "".join(parts)


def clean_markdown(markdown):
    return transform_source(markdown, lambda _source: UNAVAILABLE).replace(MARKER, UNAVAILABLE)


def _legacy_graph(value):
    if isinstance(value, str):
        raw = value.strip()
        try:
            return _legacy_graph(json.loads(raw)) if raw.startswith(("{", "[")) else _arrows(raw)
        except (ValueError, RecursionError):
            return None
    if not isinstance(value, dict):
        return None
    if "nodes" in value and "edges" in value:
        return value
    if elements := value.get("elements"):
        if not isinstance(elements, list):
            return None
        labels = {item.get("containerId"): item.get("text") for item in elements if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("containerId"), str)}
        nodes = [{"id": item.get("id"), "label": labels.get(item.get("id")) or item.get("text")} for item in elements
                 if isinstance(item, dict) and isinstance(item.get("id"), str) and (item.get("id") in labels or item.get("type") == "text" and not item.get("containerId"))]
        edges = [{"from": item["startBinding"].get("elementId"), "to": item["endBinding"].get("elementId")} for item in elements
                 if isinstance(item, dict) and item.get("type") == "arrow" and isinstance(item.get("startBinding"), dict) and isinstance(item.get("endBinding"), dict)]
        return {"nodes": nodes, "edges": edges}
    return next((graph for key in ("mermaid", "plantuml", "excalidraw", "diagram_source", "diagram_code")
                 if key in value and (graph := _legacy_graph(value[key]))), None)


def _arrows(raw):
    labels, edges = {}, []
    for line in raw.splitlines()[:250]:
        line = line.strip()
        if re.match(r"^(?:participant|actor|component|database|queue|rectangle)\s+", line):
            value = re.split(r"\s+", line, maxsplit=1)[1]
            parts = re.split(r"\s+as\s+", value, maxsplit=1, flags=re.I)
            if len(parts) == 2:
                left, right = parts
                identifier, label = (right, left) if left.startswith('"') else (left, right)
            else:
                identifier = label = parts[0]
            labels[identifier.strip()] = label.strip('"[] ')
        for identifier, label in re.findall(r'([\w.-]+)\s*[\[({]+\s*"?([^\]\)}"\n]+)"?\s*[\])}]+', line):
            labels[identifier] = label.strip()
        arrow = re.match(r'^([\w.-]+)(?:\s*[\[({][^\n]*?[\])}])?\s*[-.=]+>+\s*(?:\|[^|]*\|\s*)?([\w.-]+)', line)
        if arrow:
            start, end = arrow.groups()
            labels.setdefault(start, start)
            labels.setdefault(end, end)
            edges.append({"from": start, "to": end})
    return {"nodes": [{"id": key, "label": value} for key, value in labels.items()], "edges": edges} if edges else None


def _graph(source):
    raw = _legacy_graph(source)
    if not raw or not isinstance(raw.get("nodes"), list) or not isinstance(raw.get("edges"), list):
        raise ValueError("No drawable diagram")
    nodes = {}
    for node in raw["nodes"][:18]:
        if isinstance(node, dict) and (key := plain(node.get("id"), 80)) and (label := plain(node.get("label"), 95)):
            nodes.setdefault(key, label)
    arrows = []
    for edge in raw["edges"][:40]:
        if not isinstance(edge, dict):
            continue
        start, end = plain(edge.get("from"), 80), plain(edge.get("to"), 80)
        if start in nodes and end in nodes and start != end and (start, end) not in arrows:
            arrows.append((start, end))
    if len(nodes) < 2 or not arrows:
        raise ValueError("No drawable diagram")
    return nodes, arrows


def layout(nodes, arrows):
    pending = dict.fromkeys(nodes)
    layers = []
    while pending:
        blocked = {end for start, end in arrows if start in pending and end in pending}
        keys = [key for key in pending if key not in blocked] or [next(iter(pending))]
        for offset in range(0, len(keys), 3):
            layers.append(keys[offset:offset + 3])
        for key in keys:
            del pending[key]
    width = max(360, max(map(len, layers)) * 235 + 40)
    height = len(layers) * 132 + 40
    positions = {key: (int(width / 2 + (col - (len(layer) - 1) / 2) * 235), row * 132 + 72)
                 for row, layer in enumerate(layers) for col, key in enumerate(layer)}
    return width, height, positions


def render(source, appearance=None):
    nodes, arrows = _graph(source)
    width, height, positions = layout(nodes, arrows)
    fills = {}
    if isinstance(source, dict) and source.get("diagram_format"):
        formats.validate(source)
        for node in source["nodes"]:
            if "x" in node and "y" in node:
                positions[node["id"]] = (round(node["x"])+100, round(node["y"])+33)
            if "fill" in node:
                fills[node["id"]] = node["fill"]
        width = max(x+120 for x,y in positions.values())
        height = max(y+53 for x,y in positions.values())
    colors = appearance["palette"] if appearance else {
        "background": "#f4f8fc", "panel": "#e3f1e9", "ink": "#153647", "primary": "#3d6a55", "secondary": "#4a6c89",
    }
    background, panel, ink, primary, secondary = (colors[key] for key in ("background", "panel", "ink", "primary", "secondary"))
    family = appearance["family"] if appearance else "sans-serif"
    sequence = isinstance(source,dict) and source.get("kind")=="sequence" and source.get("diagram_format")=="mermaid"
    if sequence:
        width, height = 240*len(nodes), 125+64*len(source["edges"])
        positions = {key:(120+i*240,48) for i,key in enumerate(nodes)}
    raster = Image.new("RGB", (width, height), background)
    draw = ImageDraw.Draw(raster)
    font = ImageFont.load_default(size=16)
    if appearance:
        filenames = {"sans-serif": ("segoeui.ttf", "DejaVuSans.ttf"), "serif": ("georgia.ttf", "DejaVuSerif.ttf"),
                     "monospace": ("consola.ttf", "DejaVuSansMono.ttf")}
        for filename in filenames[family]:
            try:
                font = ImageFont.truetype(filename, size=16)
                break
            except OSError:
                continue
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
           f'<rect width="{width}" height="{height}" fill="{background}"/>']
    if sequence:
        for x,y in positions.values():
            svg.append(f'<path d="M{x} 81 V{height-12}" stroke="{secondary}" stroke-dasharray="5 5"/>')
            for top in range(81,height-12,10):
                draw.line((x,top,x,top+5),fill=secondary)
        arrows = [(e["from"],e["to"]) for e in source["edges"]]
    for index,(start, end) in enumerate(arrows):
        x1, y1 = positions[start]
        x2, y2 = positions[end]
        color = secondary
        direction = 1 if y2 > y1 else -1
        if sequence:
            y1 = y2 = 125+index*64
            label = source["edges"][index].get("label","Request")
            for j,line in enumerate(wrap(label,width=28,max_lines=2,placeholder="...")):
                ly = y1-28+j*15
                svg.append(f'<text x="{(x1+x2)//2}" y="{ly}" text-anchor="middle" fill="{ink}" font-family="{family}" font-size="14">{escape(line)}</text>')
                draw.text(((x1+x2)//2,ly-4),line,font=font,anchor="mm",fill=ink)
            points = [(x1,y1),(x2,y2)]
        elif y2 != y1:
            y1 += direction * 33
            y2 -= direction * 37
            mid = (y1 + y2) / 2
            points = [(x1, y1), (x1, mid), (x2, mid), (x2, y2)]
        else:
            direction = 1 if x2 > x1 else -1
            x1 += direction * 100
            x2 -= direction * 104
            points = [(x1, y1), (x2, y2)]
        angle = math.atan2(y2 - points[-2][1], x2 - points[-2][0])
        tip = [(x2, y2), (x2 - 11*math.cos(angle-.5), y2 - 11*math.sin(angle-.5)), (x2 - 11*math.cos(angle+.5), y2 - 11*math.sin(angle+.5))]
        polygon = " ".join(f"{x:.1f},{y:.1f}" for x,y in tip)
        path = " ".join(f"{x},{y}" for x,y in points)
        svg.extend((f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2"/>', f'<polygon points="{polygon}" fill="{color}"/>'))
        draw.line(points, fill=color, width=2)
        draw.polygon(tip, fill=color)
    for key, label in nodes.items():
        x,y = positions[key]
        panel = fills.get(key, colors["panel"])
        svg.append(f'<rect x="{x-100}" y="{y-33}" width="200" height="66" rx="9" fill="{panel}" stroke="{primary}"/>')
        draw.rounded_rectangle((x-100,y-33,x+100,y+33), radius=9, fill=panel, outline=primary, width=1)
        lines = wrap(label, width=20, max_lines=3, placeholder="...")
        for index, line in enumerate(lines):
            yy=y+(index-(len(lines)-1)/2)*18
            svg.append(f'<text x="{x}" y="{yy+5}" text-anchor="middle" font-family="{family}" font-size="15" fill="{ink}">{escape(line)}</text>')
            draw.text((x, yy), line, font=font, anchor="mm", fill=ink)
    svg.append("</svg>")
    png = BytesIO()
    raster.save(png, format="PNG")
    return "".join(svg).encode(), png.getvalue()


def asset_details(row):
    return {"id": row["id"], "diagram_type": row["diagram_type"], "diagram_title": row["title"], "alt_text": row["alt"],
            "rendered_image_url": f"/api/studio/diagrams/{row['id']}/svg", "fallback_image_url": f"/api/studio/diagrams/{row['id']}/png"}


def _persist(tenant, job_id, source, appearance=None):
    raw = source if isinstance(source, str) else json.dumps(source, sort_keys=True, ensure_ascii=False)
    if len(raw) > 32000:
        raise ValueError("Diagram exceeds size limit")
    theme_key = ":" + json.dumps(appearance, sort_keys=True) if appearance else ""
    identifier = str(uuid5(NAMESPACE_URL, f"{tenant}:{job_id}:diagram:{raw}{theme_key}"))
    if existing := lookup(identifier, tenant):
        return asset_details(existing)
    svg, png = render(source, appearance)
    meta = source if isinstance(source, dict) else {}
    fields = {"id": identifier, "tenant": tenant, "job_id": job_id, "diagram_type": "architecture",
              "title": plain(meta.get("title"), 150) or "Architecture diagram",
              "alt": plain(meta.get("alt"), 400) or "Architecture components and their connections",
              "svg": svg, "png": png, "source": raw}
    try:
        with store.engine.begin() as connection:
            connection.execute(insert(assets).values(**fields))
    except IntegrityError:
        if not lookup(identifier, tenant):
            raise
    return asset_details(fields)


def lookup(identifier, tenant=None):
    statement = select(assets).where(assets.c.id == identifier)
    statement = statement.where(assets.c.tenant == tenant) if tenant is not None else statement.where(assets.c.public.is_(True))
    with store.engine.connect() as connection:
        return connection.execute(statement).mappings().first()


def approve_asset(identifier, tenant):
    with store.engine.begin() as connection:
        connection.execute(update(assets).where(assets.c.id == identifier, assets.c.tenant == tenant).values(public=True))


def _markdown_image(detail):
    alt = re.sub(r"[\[\]\\]", "", detail["alt_text"])
    return f"![{alt}]({detail['rendered_image_url']})"


def compose(tenant, job_id, article, source=None, appearance=None):
    rendered = []

    def embed(candidate):
        if len(rendered) >= MAX_DIAGRAMS:
            return UNAVAILABLE
        try:
            detail = _persist(tenant, job_id, candidate, appearance)
        except (ValueError, TypeError, OSError, RecursionError):
            return UNAVAILABLE
        if detail not in rendered:
            rendered.append(detail)
        return _markdown_image(detail)

    article = transform_source(article, embed)
    if MARKER in article:
        substitute = embed(source) if source else UNAVAILABLE
        article = article.replace(MARKER, substitute, 1).replace(MARKER, "")
    elif not rendered and not IMAGE_REF.search(article) and UNAVAILABLE not in article:
        figure = embed(source) if source else UNAVAILABLE
        heading = re.search(r"^#{2,3}\s+[^\n]*(?:architecture|workflow|data flow)[^\n]*\n", article, flags=re.M|re.I)
        if heading:
            point = heading.end()
            article = article[:point] + f"\n{figure}\n\n" + article[point:]
        else:
            main, divider, references = article.partition("\n## References")
            article = main.rstrip() + f"\n\n## Architecture diagram\n\n{figure}\n\n" + (divider + references if divider else "")
    return article, rendered


def public_result(tenant, job_id, result):
    body = result.get("article")
    if not isinstance(body, str):
        return result
    raw = result.get("diagrams")
    if "diagram_report" in result or (not isinstance(raw,dict) and clean_markdown(body)==body and MARKER not in body):
        # Reading an ordinary draft must not append a synthetic section that is absent
        # from the stored version and the improvement preview.
        article, rendered = clean_markdown(body), []
    else:
        article, rendered = compose(tenant, job_id, body, raw if isinstance(raw, dict) else None)
    for match in IMAGE_REF.finditer(article):
        row = lookup(match[3], tenant)
        if row and row["job_id"] == job_id:
            detail = asset_details(row)
            if detail not in rendered:
                rendered.append(detail)
    direct = {"Medium", "Hashnode", "Dev.to", "WordPress", "LinkedIn Article"}
    derivatives = {key: (article if key in direct and value == body else clean_markdown(value)) for key,value in result.get("derivatives", {}).items() if isinstance(value, str)}
    return {**result, "article": article, "diagrams": rendered, "derivatives": derivatives}
