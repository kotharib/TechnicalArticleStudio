"""Editable architecture formats supported by the Studio renderer."""
import base64
import re
import zlib
from urllib.parse import unquote
from xml.etree import ElementTree as ET

IDENT = r"[A-Za-z_][A-Za-z0-9_-]{0,63}"
COLOR = r"#[0-9a-fA-F]{6}"


def choose_format(topic):
    return "drawio" if re.search(r"\bazure\b|\.net\b|enterprise architecture|cloud deployment", topic, re.I) else "mermaid"


def validate(graph):
    nodes, edges = graph.get("nodes"), graph.get("edges")
    if not isinstance(nodes, list) or not 2 <= len(nodes) <= 18 or not isinstance(edges, list) or not 1 <= len(edges) <= 40:
        raise ValueError("Use 2-18 components and 1-40 connectors.")
    ids = set()
    for node in nodes:
        if not isinstance(node, dict):
            raise ValueError("Invalid component.")
        key, label = node.get("id"), node.get("label")
        if not isinstance(key, str) or not re.fullmatch(IDENT, key) or key in ids:
            raise ValueError("Component identifiers must be unique.")
        if not isinstance(label, str) or not label.strip() or len(label) > 95 or re.search(r'[<>\x00-\x1f]', label):
            raise ValueError("Use short plain-text labels.")
        ids.add(key)
        for axis in ("x", "y"):
            if axis in node and (type(node[axis]) not in (float, int) or not 0 <= node[axis] <= 3000):
                raise ValueError("Position outside supported canvas.")
        if "fill" in node and not re.fullmatch(COLOR, str(node["fill"])):
            raise ValueError("Invalid component colour.")
    for edge in edges:
        if not isinstance(edge, dict) or any(not isinstance(edge.get(k), str) or edge[k] not in ids for k in ("from","to")) or edge["from"] == edge["to"]:
            raise ValueError("Connector has an invalid endpoint.")
        if "label" in edge and (not isinstance(edge["label"],str) or not re.fullmatch(r"[^<>;\r\n]{1,80}",edge["label"])):
            raise ValueError("Use plain-text message labels.")
    return graph


def encode(graph, fmt):
    validate(graph)
    if fmt == "mermaid":
        if graph.get("kind")=="sequence":
            lines = ["sequenceDiagram"]
            lines += [f'    participant {n["id"]} as {n["label"]}' for n in graph["nodes"]]
            lines += [f'    {e["from"]}->>{e["to"]}: {e.get("label","Request")}' for e in graph["edges"]]
            return "\n".join(lines)
        lines = ["flowchart TD"]
        for n in graph["nodes"]:
            label = n["label"].replace("#", "#35;").replace('"', "#quot;")
            lines.append(f'    {n["id"]}["{label}"]')
        return "\n".join(lines + [f'    {e["from"]} --> {e["to"]}' for e in graph["edges"]])
    model = ET.Element("mxGraphModel")
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")
    for i, n in enumerate(graph["nodes"]):
        cell = ET.SubElement(root, "mxCell", id=n["id"], parent="1", vertex="1", value=n["label"],
                             style="rounded=1;whiteSpace=wrap;html=0;fillColor="+n.get("fill","#e3f1e9")+";")
        ET.SubElement(cell, "mxGeometry", x=str(n.get("x", 30+i%3*245)), y=str(n.get("y",30+i//3*132)),
                      width="200", height="66", attrib={"as":"geometry"})
    for i,e in enumerate(graph["edges"]):
        cell = ET.SubElement(root,"mxCell",id=str(i+2),parent="1",edge="1",source=e["from"],target=e["to"],value=e.get("label",""))
        ET.SubElement(cell,"mxGeometry",relative="1",attrib={"as":"geometry"})
    return ET.tostring(model,encoding="unicode")


def safe_xml(raw):
    if len(raw)>64000 or re.search(r"<!|<\?",raw):
        raise ValueError("Unsupported XML construct.")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("Invalid Draw.io XML.") from exc


def decode(raw, fmt):
    nodes, edges = [], []
    if fmt == "mermaid":
        lines = [s.strip() for s in raw.splitlines() if s.strip()]
        if lines and lines[0]=="sequenceDiagram":
            for line in lines[1:]:
                participant = re.fullmatch(rf"participant ({IDENT}) as (.+)",line)
                message = re.fullmatch(rf"({IDENT})->>({IDENT}): (.+)",line)
                if participant:
                    nodes.append({"id":participant[1],"label":participant[2]})
                elif message:
                    edges.append({"from":message[1],"to":message[2],"label":message[3]})
                else:
                    raise ValueError("Unsupported sequence statement.")
            return validate({"nodes":nodes,"edges":edges,"kind":"sequence"})
        if not lines or lines.pop(0) != "flowchart TD":
            raise ValueError("Use a flowchart TD with named components and directed connectors.")
        for line in lines:
            node = re.fullmatch(rf'({IDENT})\["([^"]+)"\]',line)
            edge = re.fullmatch(rf"({IDENT})\s*-->\s*({IDENT})",line)
            if node:
                nodes.append({"id":node[1],"label":node[2].replace("#quot;",'"').replace("#35;","#")})
            elif edge:
                edges.append({"from":edge[1],"to":edge[2]})
            else:
                raise ValueError("Unsupported Mermaid statement.")
    else:
        model = safe_xml(raw)
        if model.tag == "mxfile":
            pages = model.findall("diagram")
            if len(pages)!=1:
                raise ValueError("Use one diagram page.")
            model = pages[0].find("mxGraphModel")
            if model is None:
                try:
                    decoder = zlib.decompressobj(-15)
                    data = decoder.decompress(base64.b64decode(pages[0].text or "",validate=True),64001)
                    if len(data)>64000 or not decoder.eof:
                        raise ValueError("Invalid page size.")
                    model = safe_xml(unquote(data.decode()))
                except (ValueError,zlib.error) as exc:
                    raise ValueError("Invalid Draw.io page.") from exc
        if model.tag!="mxGraphModel" or model.find("root") is None or any(el.tag not in {"mxGraphModel","root","mxCell","mxGeometry","mxPoint","Array"} for el in model.iter()):
            raise ValueError("Unsupported Draw.io document.")
        cells = model.findall("./root/mxCell")
        cell_ids = [cell.get("id") for cell in cells]
        if None in cell_ids or len(set(cell_ids)) != len(cells):
            raise ValueError("Every cell must have a unique identifier.")
        ids = {cell.get("id"): f"N{i+1}" for i,cell in enumerate(c for c in cells if c.get("vertex")=="1")}
        for cell in cells:
            if any(key.lower() in {"link","href","src"} for key in cell.attrib):
                raise ValueError("Linked diagram elements are unsupported.")

            if cell.get("vertex")=="1":
                geom = cell.find("mxGeometry")
                if geom is None:
                    raise ValueError("Missing node geometry.")
                style = cell.get("style","")
                if re.search(r"image|shape=|url\(|https?:",style,re.I):
                    raise ValueError("Use plain architecture components.")
                fill = re.search(r"(?:^|;)fillColor=(#[\da-fA-F]{6})(?:;|$)",style)
                nodes.append({"id":ids[cell.get("id")],"label":cell.get("value",""),"x":float(geom.get("x",0)),
                              "y":float(geom.get("y",0)),**({"fill":fill[1]} if fill else {})})
            elif cell.get("edge")=="1":
                edges.append({"from":ids.get(cell.get("source")),"to":ids.get(cell.get("target")),
                              **({"label":cell.get("value")} if cell.get("value") else {})})
    return validate({"nodes":nodes,"edges":edges})


def prepare(graph, fmt, topic, section=None, version=1, appearance=None, automatic_layout=False):
    """Normalize agent/legacy identifiers once and retain geometry in both export formats."""
    from diagram_rendering import layout
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("edges"),list):
        raise ValueError("Expected a component graph.")
    ids = {}
    nodes = []
    for i,node in enumerate(graph["nodes"]):
        if not isinstance(node,dict) or not isinstance(node.get("id"),str) or node["id"] in ids:
            raise ValueError("Invalid or duplicate component.")
        key = ids[node["id"]] = f"N{i+1}"
        nodes.append({**{k:node[k] for k in ("label","x","y","fill") if k in node},"id":key})
    edges = []
    for edge in graph["edges"]:
        if not isinstance(edge,dict) or any(not isinstance(edge.get(k),str) or edge[k] not in ids for k in ("from","to")):
            raise ValueError("Connector has an unknown endpoint.")
        edges.append({**{k:ids[edge[k]] for k in ("from","to")},**({"label":edge["label"]} if "label" in edge else {})})
    g = validate({"nodes":nodes,"edges":edges})
    _,_,positions = layout([n["id"] for n in nodes],[(e["from"],e["to"]) for e in edges])
    for n in nodes:
        x,y = positions[n["id"]]
        if automatic_layout or "x" not in n or "y" not in n:
            n.update(x=x-100,y=y-33)
        if appearance:
            n.setdefault("fill",appearance["palette"]["panel"])
    if graph.get("kind")=="sequence":
        g["kind"]="sequence"
    if g.get("kind")!="sequence":
        for index,left in enumerate(nodes):
            for right in nodes[index+1:]:
                if abs(left["x"]-right["x"])<200 and abs(left["y"]-right["y"])<66:
                    raise ValueError("Two components overlap. Reposition them or choose Improve layout.")
    fmt = choose_format(topic) if fmt=="auto" else fmt
    if fmt=="mermaid" and g.get("kind")=="sequence" and any(";" in n["label"] for n in nodes):
        raise ValueError("Sequence participant labels cannot contain a semicolon.")
    return {**g,"title":graph.get("title") or "Architecture diagram","alt":graph.get("alt") or "Architecture components and connections",
            "diagram_format":fmt,"diagram_source":encode(g,fmt),"section_id":section,"version":version,"appearance":appearance}
