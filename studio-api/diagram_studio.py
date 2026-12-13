"""Create immutable diagram previews; article_library commits the chosen preview."""
import re

import section_diagrams
import architecture_formats as formats
import diagram_rendering as diagrams
import store
from agents.document_editor import outline
from agents.visual_content_agent import BrandingProfile
from article_state import ArticleStateManager


def preview(tenant, job, item, *, fmt="auto", target=None, section="article", action="generate", source=None, instruction="", base=None):
    import workflow
    result = item["result"]
    article = diagrams.public_result(tenant, job, result)["article"]
    sections = outline(article)[1]
    selected = next((s for s in sections if s.id == section or (
        section.startswith("paragraph:") and section[10:].isdigit() and s.start <= int(section[10:]) < s.end)),None)
    if section != "article" and not selected:
        raise ValueError("Select a current article section.")
    matches = list(diagrams.IMAGE_REF.finditer(article))
    match = next((m for m in matches if m[3] == target),None)
    if target and not match:
        raise ValueError("The selected diagram is no longer in this article.")
    if match:
        line = article.count("\n",0,match.start())
        containing = next((s for s in sections if s.start <= line < s.end),None)
        if selected and selected != containing:
            raise ValueError("The selected diagram belongs to another section.")
        selected = containing
    row = diagrams.lookup(base or target,tenant) if base or target else None
    if (base or target) and (not row or row["job_id"] != job):
        raise ValueError("Diagram unavailable.")
    previous = {}
    if row:
        previous = diagrams._legacy_graph(row["source"]) or {}
    brand_data = ArticleStateManager(tenant,job).get("visual_brand")
    brand = BrandingProfile(**brand_data) if brand_data else BrandingProfile.configured()
    appearance = previous.get("appearance") or {"palette":brand.palette,"family":brand.family}
    if "visually consistent" in instruction.lower():
        appearance = {"palette":brand.palette,"family":brand.family}
        previous = {**previous,"nodes":[{k:v for k,v in node.items() if k!="fill"} for node in previous.get("nodes",[])]}
    context = selected.body if selected else article
    topic = item["input"]["topic"]
    if fmt=="auto":
        fmt = previous.get("diagram_format") or formats.choose_format(topic+" "+instruction+" "+(selected.title if selected else "")+" "+context[:1400])
    if not section_diagrams.settings()[fmt]:
        raise ValueError("This diagram format is disabled in Administration.")
    if source is not None:
        graph = {**previous, **formats.decode(source,fmt)}
    elif action in {"layout","convert"}:
        if not previous:
            raise ValueError("Select an existing diagram first.")
        graph = previous
    else:
        graph = workflow.diagram_agent({"article":context,"instruction":instruction,"previous":previous})
        if re.search(r"\bsequence diagram\b",instruction,re.I) and isinstance(graph,dict):
            graph = {**graph,"kind":"sequence"}
    prepared = formats.prepare(graph,fmt,topic,selected.id if selected else section,
                               result.get("revision",0)+1,appearance,action=="layout")
    prepared["updated_at"] = store.now().isoformat()
    prepared["created_at"] = previous.get("created_at") or prepared["updated_at"]
    asset = diagrams._persist(tenant,job,prepared,appearance)
    image = diagrams._markdown_image(asset)
    if match:
        body = article[:match.start()] + image + article[match.end():]
    elif selected:
        lines = article.splitlines(keepends=True)
        placeholder = next((i for i in range(selected.start+1,selected.end) if lines[i].strip()==diagrams.UNAVAILABLE),None)
        if placeholder is None:
            lines.insert(selected.end,"\n"+image+"\n\n")
        else:
            lines[placeholder] = image+"\n"
        body = "".join(lines)
    elif diagrams.UNAVAILABLE in article:
        body = article.replace(diagrams.UNAVAILABLE,image,1)
    else:
        main,refs,tail = article.partition("\n## References")
        body = main.rstrip()+"\n\n"+image+"\n"+refs+tail
    return {"asset":asset,"article":body,"format":fmt}


def copilot(tenant,job,item,instruction,scope):
    if not section_diagrams.settings()["editing"]:
        raise ValueError("Manual diagram editing is disabled.")
    article = diagrams.public_result(tenant,job,item["result"])["article"]
    sections = outline(article)[1]
    section = next((s for s in sections if s.id==scope or (
        scope.startswith("paragraph:") and scope[10:].isdigit() and s.start <= int(scope[10:]) < s.end)),None)
    text = instruction.casefold()
    if not section and scope=="article":
        named_sections = [s for s in sections if s.title.casefold() in text or
                          ("implementation section" in text and "implementation" in s.title.casefold())]
        if len(named_sections)==1:
            section = named_sections[0]
            scope = section.id
    matches = list(diagrams.IMAGE_REF.finditer(section.body if section else article))
    fmt = "drawio" if re.search(r"draw\.?io",text) else "mermaid" if "mermaid" in text else "auto"
    if re.search(r"\b(add|insert)\b.*sequence diagram",text):
        matches = []
    if "workflow diagrams" in text:
        owners = [s for s in sections if re.search(r"rag|agent|workflow|pipeline|process",s.title,re.I)]
        matches = [m for m in matches if any(m[0] in s.body for s in owners)]
        if not matches:
            return article,"Choose a section containing a workflow diagram."
    bulk = bool(re.search(r"\ball\b|workflow diagrams",text))
    if len(matches)>1:
        terms = [w for w in ("azure","rag","implementation","multi-agent","sequence","workflow") if w in text]
        def in_heading(match):
            return any(match[0] in s.body and any(w in s.title.lower() for w in terms) for s in sections)
        filtered = [m for m in matches if in_heading(m)]
        if not filtered:
            filtered = [m for m in matches if any(w in m[1].lower() for w in terms)]
        if filtered and "all" not in text:
            matches = filtered
        if len(matches)>1 and not bulk:
            return article,"Select the section containing the diagram to edit."
    action = "layout" if "layout" in text or "visually consistent" in text else "convert" if fmt!="auto" and matches else "generate"
    revised = article
    failed_sections = []
    if action=="generate" and bulk:
        allowed = [section] if section else sections
        planned = {p["section"] for p in item["result"].get("diagram_report",[])}
        failed_sections = [s.title for s in allowed if s.title in planned and not diagrams.IMAGE_REF.search(s.body)]
    for match in matches or ([] if failed_sections else [None]):
        current = {**item,"result":{**item["result"],"article":revised}}
        proposal = preview(tenant,job,current,fmt=fmt,target=match[3] if match else None,section=scope, instruction=instruction,action=action)
        revised = proposal["article"]
    for name in failed_sections:
        destination = next(s.id for s in outline(revised)[1] if s.title==name)
        current = {**item,"result":{**item["result"],"article":revised}}
        revised = preview(tenant,job,current,section=destination,instruction=instruction)["article"]
    return revised,"Review the rendered diagrams before applying."
