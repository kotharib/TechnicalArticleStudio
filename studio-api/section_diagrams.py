"""Plan section diagrams and materialize them with the existing secured renderer."""
import re
from textwrap import wrap
from typing import Literal

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import JSON, Column, String, Table, select

import architecture_formats as formats
import diagram_rendering as diagrams
import store


class DiagramSettings(BaseModel):
    automatic: bool = True
    preferred: Literal["auto","mermaid","drawio","none"] = "auto"
    mermaid: bool = True
    drawio: bool = True
    require_architecture: bool = False
    validate_before_completion: bool = True
    brand: bool = True
    editing: bool = True
    block_failure: bool = True
    retries: int = Field(default=1, ge=0, le=3)


SETTINGS = Table("studio_generation_settings",store.schema,Column("name",String(32),primary_key=True),Column("value",JSON,nullable=False))


def settings():
    with store.engine.connect() as conn:
        values = conn.execute(select(SETTINGS.c.value).where(SETTINGS.c.name=="diagrams")).scalar_one_or_none()
    return DiagramSettings(**(values or {})).model_dump()


def save_settings(value, actor):
    import provider_registry as registry
    with store.engine.begin() as conn:
        stmt = registry._insert(SETTINGS).values(name="diagrams",value=value.model_dump())
        conn.execute(stmt.on_conflict_do_update(index_elements=[SETTINGS.c.name],set_={"value":value.model_dump()}))
        registry._record(conn,actor,"diagram-settings:update")


FOCUSES = [
    (r"\brag\b|retrieval.augmented","RAG workflow","mermaid"),
    (r"multi[- ]agent|agentic|agent orchestration","Multi-agent workflow","mermaid"),
    (r"azure|enterprise architecture|cloud deployment|network architecture|detailed system architecture|\.net","Deployment architecture","drawio"),
    (r"sequence","Sequence diagram","mermaid"),
    (r"architect|process|workflow|pipeline|component|data flow","System flow","mermaid"),
]


def specialize(headings,topic):
    """Ensure distinct technical subjects in compound topics have a place in the outline."""
    focuses = [(pattern,name) for pattern,name,_ in FOCUSES[:3] if re.search(pattern,topic,re.I)]
    if len(focuses)<2 or not headings:
        return headings
    headings = headings.copy()
    reserved = set()
    for pattern,name in focuses:
        exact = next((i for i,h in enumerate(headings) if i not in reserved and re.search(pattern,h,re.I)),None)
        if exact is not None and sum(bool(re.search(p,headings[exact],re.I)) for p,_ in focuses)>1:
            headings[exact] = name if name!="Deployment architecture" else "Azure architecture" if "azure" in topic.lower() else name
        if exact is None:
            candidates = [i for i,h in enumerate(headings) if i not in reserved and not any(re.search(p,h,re.I) for p,_ in focuses)]
            if not candidates:
                candidates = [i for i in range(len(headings)) if i not in reserved]
            if not candidates:
                continue
            exact = next((i for i in candidates if i not in {0,len(headings)-1}),candidates[0])
            headings[exact] = ("Azure architecture" if "azure" in topic.lower() and name=="Deployment architecture" else name)
        reserved.add(exact)
    return headings


def plan(section, outline, spec, default_required):
    config = DiagramSettings(**(spec.get("diagram_settings") or {})).model_dump()
    preference = spec.get("diagram_format","auto")
    effective = config["preferred"] if preference=="auto" else preference
    hints = next((h for h in outline.get("diagram_plans",[]) if isinstance(h,dict) and h.get("section")==section),{})
    matched = next(((name,fmt) for pattern,name,fmt in FOCUSES if re.search(pattern,section,re.I)),None)
    kind,fmt = matched or ("System architecture",formats.choose_format(spec.get("topic","")))
    if not matched and hints.get("format") in {"mermaid","drawio"}:
        fmt = hints["format"]
    if effective in {"mermaid","drawio"}:
        fmt = effective
    elif not config[fmt]:
        fmt = "drawio" if fmt=="mermaid" else "mermaid"
    enabled = config["automatic"] and effective!="none"
    required = enabled and bool(matched or default_required or hints.get("required") is True)
    def strings(key):
        values = hints.get(key)
        return [s[:100] for s in values[:18] if isinstance(s,str)] if isinstance(values,list) else []
    if config["require_architecture"] and re.search(r"architect|deployment|network|system design",section,re.I) and kind=="System flow":
        kind = "System architecture"
    return {"section":section,"purpose":str(hints.get("purpose") or f"Explain the {kind.lower()} described in this section.")[:250],
            "diagram_type":kind,"format":fmt,"required":required,"available":config[fmt],"placement":"section_end",
            "components":strings("components"),"connections":strings("connections")}


# A retry can derive a graph from explicitly named actors in relational sentences.
# Keep endpoints in textual order and recognize active-voice relationships only.
_ENTITY = r"(?:[A-Z][\w-]*(?: [A-Z][\w-]*){0,4})"
_RELATION = re.compile(rf"(?P<start>{_ENTITY})\s+(?i:calls|queries|invokes|contacts|uses|searches|interacts with|connects to|assigns|delegates to|sends (?:a request|results|evidence|passages) to)\s+(?:(?i:the|an?)\s+)?(?P<end>{_ENTITY})\b")


def explicit_graph(body, plan):
    labels, edges = {}, []
    received = re.compile(rf"(?P<end>{_ENTITY}) (?i:receives) [^.!?\n]{{1,90}}? (?i:from the|from) (?P<start>{_ENTITY})")
    # Resolve an immediately following "It" only when the preceding sentence names its subject.
    antecedent = re.compile(rf"(?P<actor>{_ENTITY}) (?i:analyzes|directs|manages|plans) [^.!?\n]{{1,160}}[.]\s+It (?P<action>assigns|delegates [^.!?\n]{{1,35}}? to)")
    resolved = antecedent.sub(lambda m: m[0].rsplit("It ",1)[0]+m["actor"]+" "+m["action"],body)
    relations = [*_RELATION.finditer(resolved),*received.finditer(resolved)]
    for match in sorted(relations,key=lambda match:match.start()):
        start,end = (re.sub(r"^(?:The|A|An|This|That) ", "",match[k]).rstrip(".") for k in ("start","end"))
        if {start,end} & {"It","They","He","She","This","That","We","I","These","Those"}:
            continue
        if start==end or len(set(labels) | {start,end})>10:
            continue
        a,b = (labels.setdefault(label, f"N{len(labels)+1}") for label in (start,end))
        if {"from":a,"to":b} not in edges:
            edges.append({"from":a,"to":b})
    if not edges or (plan["diagram_type"]=="Multi-agent workflow" and sum("agent" in label.lower() for label in labels)<2):
        return None
    return {"title":plan["section"],"alt":f"{next(iter(labels))} and its connections in {plan['section']}.",
            "nodes":[{"id":key,"label":label} for label,key in labels.items()],"edges":edges}


def generate(state, sections, service, appearance, agent):
    cfg = DiagramSettings(**(state["spec"].get("diagram_settings") or {})).model_dump()
    report, assets, figures = [], [], {}
    for section in sections:
        p = section["plan"].get("diagram_plan") or plan(section["section_name"],{},state["spec"],section["plan"]["required_diagrams"])
        if not p["required"]:
            continue
        body = service.composer.section_body(section)
        def build():
            if not p["available"]:
                return {"status":"failed","reason":"The selected diagram format is disabled."}
            last = ""
            strategy = "model"
            for attempt in range(cfg["retries"]+1):
                try:
                    context = section["section_name"]+"\n"+body
                    graph = explicit_graph(body,p) if p["diagram_type"]=="Multi-agent workflow" or (attempt and p["diagram_type"]!="Sequence diagram") else None
                    strategy = "section relationships" if graph else "model"
                    graph = graph or agent({**state,"article":context,"instruction":p["purpose"]+" Use only component labels found in the section or topic. "+
                                   "Planned components and connections: "+str(p["components"]+p["connections"])+". "+last})
                    if p["diagram_type"]=="Sequence diagram" and isinstance(graph,dict):
                        graph = {**graph,"kind":"sequence"}
                    graph = formats.prepare(graph,p["format"],state["spec"]["topic"],section["section_name"],
                                            appearance=appearance if cfg["brand"] else None,automatic_layout=True)
                    decoded = formats.decode(graph["diagram_source"],p["format"])
                    expected_edges = [(e["from"],e["to"]) for e in graph["edges"]]
                    if [(e["from"],e["to"]) for e in decoded["edges"]] != expected_edges:
                        raise ValueError("The editable source must preserve the planned connections.")
                    if cfg["validate_before_completion"]:
                        evidence = (context+" "+state["spec"]["topic"]).casefold()
                        terms = set(re.findall(r"\w+",evidence))
                        for node in graph["nodes"]:
                            words = set(re.findall(r"\w+",node["label"].casefold())) - {"a","an","the","and","of","for","to"}
                            if len(wrap(node["label"],width=20))>3:
                                raise ValueError("Shorten the labels so all text fits the rendered nodes.")
                            if not words or not words <= terms:
                                raise ValueError("Use component labels supported by the section.")
                    graph["created_at"] = graph["updated_at"] = store.now().isoformat()
                    asset = diagrams._persist(state["tenant"],state["job_id"],graph,graph["appearance"])
                    row = diagrams.lookup(asset["id"],state["tenant"])
                    if not row or not row["svg"].startswith(b"<svg") or not row["png"].startswith(b"\x89PNG"):
                        raise ValueError("Rendered assets unavailable.")
                    labels = {n["id"]:n["label"] for n in graph["nodes"]}
                    return {"status":"rendered","asset":asset,"generation_method":strategy,"components":list(labels.values()),
                            "connections":[f"{labels[a]} -> {labels[b]}" for a,b in expected_edges]}
                except (ValueError,OSError,httpx.HTTPError) as exc:
                    last = str(exc)[:160]
            return {"status":"failed","reason":"Diagram validation or rendering failed."}
        outcome = state["manager"].once("section_diagram:"+str(section["position"]),build)
        asset = outcome.get("asset")
        report.append({**p,"generation_method":outcome.get("generation_method"),"components":outcome.get("components",p["components"]),
                       "connections":outcome.get("connections",p["connections"]),"status":outcome["status"],"reason":outcome.get("reason"),"asset_id":asset["id"] if asset else None})
        if asset:
            assets.append(asset)
        figures[section["position"]] = diagrams._markdown_image(asset) if asset else diagrams.UNAVAILABLE
    return figures,assets,report


def inspect_revision(result,tenant,job):
    """Resolve the current image references in their own article and section."""
    from agents.document_editor import outline
    sections = outline(result.get("article",""))[1]
    required = result.get("diagram_report",[])
    resolved = {}
    for section in sections:
        for match in diagrams.IMAGE_REF.finditer(section.body):
            row = diagrams.lookup(match[3],tenant)
            if not row or row["job_id"]!=job:
                continue
            graph = diagrams._legacy_graph(row["source"]) or {}
            if graph.get("diagram_format") not in {"mermaid","drawio"} or not row["svg"] or not row["png"]:
                continue
            resolved.setdefault(section.title,[]).append((match[3],graph["diagram_format"]))
    updated = []
    for entry in required:
        candidates = resolved.get(entry["section"],[])
        found = next((pair for pair in candidates if pair[0]==entry.get("asset_id")),None)
        found = found or next(iter(candidates),None)
        updated.append({**entry,"status":"rendered" if found else "failed","asset_id":found[0] if found else None,
                        "format":found[1] if found else entry["format"],
                        "reason":None if found else entry.get("reason") or "Rendered diagram missing from the planned section."})
    return updated


def missing(result, policy, tenant, job):
    if "diagram_report" not in result:
        return False
    report = inspect_revision(result,tenant,job)
    if policy.get("require_architecture"):
        from agents.document_editor import outline
        architecture = [p for p in report if "architecture" in p["diagram_type"].lower()]
        if architecture:
            if all(p["status"]!="rendered" for p in architecture):
                return True
        else:
            candidates = [{"section":s.title,"format":"auto"} for s in outline(result.get("article",""))[1]
                          if re.search(r"architect|deployment|network|system design",s.title,re.I)]
            verified = inspect_revision({**result,"diagram_report":candidates},tenant,job)
            if not any(p["status"]=="rendered" for p in verified):
                return True
    return policy.get("block_failure",True) and any(p["status"]=="failed" for p in report)
