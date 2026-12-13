import json
import math
import os
import re
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

import httpx

import section_diagrams
import diagram_rendering
from agents.educational_editorial import JargonCleanerAgent
from article_state import ArticleState
from reader_experience import FORMATTING_GUIDANCE


DEFAULT_HEADINGS = ("Introduction", "Current challenges", "Architecture and data flow", "Implementation", "Validation and testing",
                    "Security and reliability", "Cost and performance", "Operations and observability", "Best practices",
                    "Alternatives and trade-offs", "Future outlook", "Conclusion")
MAX_RETRIES = 3
CONTINUATION_ANGLES = (
    "a concrete decision the reader still needs to make",
    "a specific failure scenario and its observable outcome",
    "a practical way to validate the approach",
    "a limitation or operating assumption that affects the design",
)


class IncompleteResponse(ValueError):
    def __init__(self, message, partial=""):
        super().__init__(message)
        self.partial = partial


class OutputLimit(IncompleteResponse):
    pass


class Resumable(ValueError):
    pass


def context_budget():
    return max(1024, int(os.getenv("STUDIO_CONTEXT_LENGTH", "16384")))


def output_budget():
    return min(max(256, int(os.getenv("STUDIO_ARTICLE_OUTPUT_BUDGET", "1000"))), context_budget() // 3)


def words(text):
    return len(text.split())


def complete_markdown_prefix(content):
    blocks, current = [], []
    fence = None
    for line in content.splitlines():
        match = re.match(r"^\s{0,3}(`{3,}|~{3,})(.*)$", line)
        if match:
            marker, suffix = match.groups()
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence) and not suffix.strip():
                fence = None
        if not line.strip() and fence is None:
            if current:
                blocks.append("\n".join(current))
                current = []
        else:
            current.append(line)
    if current and fence is None:
        last = "\n".join(current)
        if last.rstrip().endswith((".", "!", "?")) or re.fullmatch(r"\s*(`{3,}|~{3,})\s*", current[-1]):
            blocks.append(last)
    while blocks and re.fullmatch(r"#{1,6}\s+[^\n]+", blocks[-1]):
        blocks.pop()
    return "\n\n".join(dict.fromkeys(blocks)).strip()


def _text(value, fallback, limit):
    return " ".join(value.split())[:limit] if isinstance(value, str) and value.strip() else fallback


def heading_slug(heading):
    return "".join(character for character in heading.lower() if character.isalnum() or character in "_ -").replace(" ", "-")


def source_context(sources, limit=3600):
    quota = max(100, limit // max(1, len(sources)))
    return "\n\n".join(f"[{source['id']}] {source['title'][:120]}\n{source['excerpt'][:max(0,quota-135)]}" for source in sources)[:limit]


class ContinuationManager:
    def __init__(self, model):
        self.model = model

    def request(self, prompt, *, label, structured=False, tokens=None, compact=None, valid=None):
        requested = min(tokens or output_budget(), output_budget())
        for attempt in range(MAX_RETRIES+1):
            try:
                retry_prompt = (prompt + "\nReturn the complete response compactly. Use at most half the usual detail.") if attempt else prompt
                result = self.model((compact or retry_prompt) if attempt > 1 else retry_prompt, structured=structured, tokens=requested)
                if valid is not None and not valid(result):
                    raise ValueError("Response missing required fields")
                return result
            except (httpx.HTTPError, ValueError) as exc:
                if attempt == MAX_RETRIES:
                    raise Resumable(f"{label} paused after retries. Saved progress is available to continue.") from exc

    @staticmethod
    def _new_text(previous, candidate):
        # Remove repeated paragraphs and exact restart-at-last-paragraph overlap.
        seen = {" ".join(block.casefold().split()) for block in re.split(r"\n\s*\n", previous) if block.strip()}
        blocks = []
        for block in re.split(r"\n\s*\n", candidate):
            text = block.strip()
            key = " ".join(text.casefold().split())
            if key and key not in seen:
                seen.add(key)
                blocks.append(text)
        tail = "\n\n".join(blocks)
        for size in range(min(480, len(previous), len(tail)), 23, -1):
            if previous[-size:].casefold() == tail[:size].casefold():
                return tail[size:].lstrip()
        return tail

    def write(self, part, unit_words, prompt_for, save, earlier=""):
        consecutive_failures = 0
        next_words = unit_words
        minimum = max(25, math.ceil(unit_words * .90))
        for _ in range(16):
            previous = part["body"]
            remaining = max(25, min(next_words, unit_words - words(previous)))
            token_estimate = min(output_budget(), remaining * 2 + 150)
            finished = False
            start = monotonic()
            try:
                candidate = self.model(prompt_for(previous, remaining, consecutive_failures),
                                       tokens=token_estimate, target_words=remaining)
                finished = True
            except IncompleteResponse as exc:
                candidate = complete_markdown_prefix(exc.partial)
                next_words = max(25, remaining // 2)
            except (httpx.HTTPError, ValueError):
                candidate = ""
                next_words = max(25, remaining // 2)
            part["elapsed_seconds"] += monotonic()-start
            candidate = diagram_rendering.transform_source(candidate.split("<END_SECTION>", 1)[0], lambda _: "").strip()
            candidate = re.sub(r"(?sm)^\s*(?:`{3,}|~{3,})[^\n]*\n.*?(?:^\s*(?:`{3,}|~{3,})\s*$|\Z)", "", candidate).strip()
            candidate = re.sub(r"(?m)^\s*#{1,6}\s+.*$", "", candidate).strip()
            addition = self._new_text("\n\n".join(filter(None, (earlier, previous))), candidate)
            if addition:
                part["body"] = "\n\n".join(filter(None, (previous, addition)))
                consecutive_failures = 0
            else:
                consecutive_failures += 1
            # A clipped response is usable only at a safe Markdown boundary.
            part["done"] = words(part["body"]) >= (minimum if finished else unit_words)
            save()
            if part["done"]:
                return
            if consecutive_failures > MAX_RETRIES:
                break
        raise Resumable("This section paused after retries. Continue from the last saved paragraph.")


class OutlineGeneratorAgent:
    def __init__(self, continuation):
        self.continuation = continuation

    def generate(self, spec, profile, sources, preferences, guidance=""):
        length = spec["length"]
        count = 3 if length <= 1000 else 5 if length <= 3000 else 8 if length <= 5000 else 10 if length <= 8000 else 12
        options = spec.get("writing") or {}
        opens_with_story = options.get("world_class_mode") or options.get("writing_mode") == "Technical Storytelling"
        summary = "" if opens_with_story else "executive_summary under 45 words, "
        compact = (f"Return compact JSON for an outline about {spec['topic']!r}: title, subtitle, {summary}"
                   f"and exactly {count} distinct short section headings in sections. Also include diagram_plans with section, required, purpose, components and connections (short strings), and format (mermaid or drawio) where a technical diagram is useful. Give distinct headings to deployment architecture and individual workflows. No article prose beyond the summary.")
        outline = self.continuation.request(f"Create an outline for {spec['topic']} in {spec['domain']} using this editorial approach: {profile[:450]}. {compact}"
                                            f"\n{guidance}\nEditorial preferences, not evidence: {json.dumps(preferences)[:750]}\n\nEvidence:\n{source_context(sources, 2300)}",
                                            label="Outline generation", structured=True, tokens=820,
                                            compact=compact + "\n" + guidance[:1800])
        sections = outline.get("sections", [])
        headings = [_text(value, "", 125).strip(" #-") for value in sections if isinstance(value,str)] if isinstance(sections,list) else []
        unique = {heading_slug(name): name for name in headings}
        reserved = {"", "executive-summary", "contents", "references", "architecture-diagram"}
        headings = [name for slug, name in unique.items() if slug not in reserved]
        if len(headings) != count:
            headings = list(DEFAULT_HEADINGS[:count-1]) + ["Conclusion"]
        policy = spec.get("diagram_settings") or {}
        preference = spec.get("diagram_format","auto")
        if policy.get("automatic",True) and (policy.get("preferred","auto") if preference=="auto" else preference)!="none":
            headings = section_diagrams.specialize(headings,spec["topic"])
            if policy.get("require_architecture") and not any(re.search(r"architect|deployment|network|system design",h,re.I) for h in headings):
                headings.insert(max(1,len(headings)-1),"System architecture")
        return {"diagram_plans":outline.get("diagram_plans") if isinstance(outline.get("diagram_plans"),list) else [], "title": _text(outline.get("title"), spec["topic"], 220), "subtitle": _text(outline.get("subtitle"), "", 240),
                "executive_summary": "" if opens_with_story else _text(outline.get("executive_summary"), "", 950),
                "sections": headings, "opens_with_story": bool(opens_with_story),
                "story": outline.get("story") if isinstance(outline.get("story"), dict) else {}}


class SectionPlannerAgent:
    @staticmethod
    def plan(outline, sources, length, spec=None):
        headings = outline["sections"]
        weights = [1.55 if re.search(r"architect|implement|design|work.?flow", heading, re.I) else .7 if index in {0,len(headings)-1} else 1
                   for index,heading in enumerate(headings)]
        targets = [int(length*weight/sum(weights)) for weight in weights]
        targets[0] += length - sum(targets)
        unit_limit = min(280, (output_budget() - 150) // 2)
        architecture_index = next((i for i,name in enumerate(headings) if re.search(r"architect|flow|design",name,re.I)), 1)
        selected_examples = [i for i,name in enumerate(headings) if re.search(r"implementation|worked example|testing|validation",name,re.I)][:3]
        sections = []
        for index,(heading,target) in enumerate(zip(headings,targets,strict=True)):
            groups = math.ceil(target/unit_limit)
            distribution = [target//groups+int(i<target%groups) for i in range(groups)]
            terms = set(re.findall(r"\w{4,}", heading.casefold()))
            def relevance(source):
                matches = set(re.findall(r"\w{4,}", f"{source['title']} {source['excerpt']}".casefold()))
                return len(terms & matches)

            ordered = sorted(sources, key=relevance, reverse=True)
            diagram = section_diagrams.plan(heading,outline,spec or {},index==architecture_index)
            sections.append({"diagram_plan":diagram,"section_name":heading,"target_word_count":target,"source_references":[source["id"] for source in ordered[:5]],
                             "required_diagrams":diagram["required"],"required_examples":index in selected_examples,
                             "units":[{"words":amount,"subsection": ("Design and context" if i < math.ceil(groups/2) else "Practical implications") if length>5000 and groups>1 else None,
                                       "purpose": ("explain the context and central claim" if i==0 else "analyze concrete trade-offs and evidence" if i<groups-1 else "address limitations and the practical takeaway")}
                                      for i,amount in enumerate(distribution)]})
        return sections


class ArticleComposer:
    @staticmethod
    def section_body(section):
        blocks, last = [], None
        for unit, part in zip(section["plan"]["units"],section["draft"],strict=True):
            if unit["subsection"] and unit["subsection"] != last:
                blocks.append(f"### {unit['subsection']}")
            last = unit["subsection"]
            blocks.append(part["body"])
        return "\n\n".join(blocks)

    @staticmethod
    def references(sources):
        lines, citations = [], []
        for source in sources:
            label = "uploaded" if source.get("kind") == "upload" else "retrieved"
            title = re.sub(r"([\\`*_\[\]<>])", r"\\\1", source["title"])
            lines.append(f"- [{source['id']}] {title} ({label} {source['retrieved_date']})")
            if source.get("url"):
                citations.append(f"[{source['id']}]: <{source['url']}>")
        return "\n".join(lines) + "\n\n" + "\n".join(citations)

    def assemble(self, outline, sections, samples, figures=None):
        toc=[]
        used={}
        for section in sections:
            heading = section["section_name"]
            slug = heading_slug(heading)
            used[slug] = used.get(slug, -1)+1
            suffix = f"-{used[slug]}" if used[slug] else ""
            toc.append(f"- [{heading}](#{slug}{suffix})")
        parts = [f"# {outline['title']}", outline["subtitle"], "## Executive summary\n\n"+outline["executive_summary"] if outline["executive_summary"] else ""]
        contents = "## Contents\n\n"+"\n".join(toc)
        if not outline.get("opens_with_story"):
            parts.append(contents)
        for section in sections:
            parts.append(f"## {section['section_name']}\n\n"+self.section_body(section))
            if figures is not None:
                parts.append(figures.get(section["position"],""))
            elif section["plan"]["required_diagrams"]:
                parts.append(diagram_rendering.MARKER)
            for sample in samples:
                if sample["position"] == section["position"]:
                    fence = "`"*max(3,1+max((len(run) for run in re.findall(r"`+",sample["code"])),default=0))
                    parts.append(f"### {sample['title']}\n\n{fence}{sample['language']}\n{sample['code']}\n{fence}")
            if outline.get("opens_with_story") and section["position"] == 0:
                parts.append(contents)
        return "\n\n".join(part for part in parts if part)

    @staticmethod
    def add_references(article, references):
        return f"{article}\n\n## References\n\n{references}"


class ArticleBuilderService:
    def __init__(self, state, continuation):
        self.state = state
        self.ledger = state["manager"]
        self.continuation = continuation
        self.composer = ArticleComposer()

    def outline(self, profile, learning_context, guidance=""):
        return self.ledger.once("outline", lambda: OutlineGeneratorAgent(self.continuation).generate(
            self.state["spec"], profile, self.state["sources"], learning_context(), guidance))

    def build_sections(self, outline, profile, guidance=""):
        spec, sources = self.state["spec"], self.state["sources"]
        plan = self.ledger.once("plan", lambda:SectionPlannerAgent.plan(outline,sources,spec["length"],spec))
        self.ledger.initialize_sections(plan)
        sections = self.ledger.list_sections()
        synthesis = json.dumps(self.state["synthesis"])[:650]
        sources_by_id = {source["id"]: source for source in sources}
        for section in sections:
            heading = section["section_name"]
            references = [sources_by_id[identifier] for identifier in section["plan"]["source_references"]]
            if all(part["done"] for part in section["draft"]):
                continue
            for index,(part,unit) in enumerate(zip(section["draft"],section["plan"]["units"],strict=True),1):
                if part["done"]:
                    continue
                self.ledger.phase(ArticleState.GENERATING_SECTION, heading, index)
                self.ledger.save_section(section)
                sibling = "\n\n".join(piece["body"] for piece in section["draft"][:index-1])

                def prompt(previous, amount, failures):
                    context = (sibling + "\n\n" + previous)[-1300:].strip()
                    purpose = unit["purpose"]
                    diagram = section["plan"].get("diagram_plan") or {}
                    if diagram.get("required"):
                        purpose += ". Explain the components and their connections for "+diagram["purpose"]+" "+", ".join(diagram["components"])
                    if outline.get("opens_with_story") and section["position"] == 0 and index == 1 and not previous:
                        purpose = "Open with a relatable concrete scene and a person or team facing a problem. Introduce theory only after that scene."
                    elif (outline.get("opens_with_story") and section["position"] == len(sections)-1
                          and index == len(section["draft"]) and not previous):
                        purpose = "Resolve the opening scenario and finish with memorable takeaways and specific practical advice."
                    formatting = FORMATTING_GUIDANCE
                    if index == 1:
                        formatting += (" Include labelled What, Why, Summary and Example blocks, separated by blank lines. "
                                       "Start with a story before the reader cues.")
                    if index == len(section["draft"]):
                        formatting += " Finish with a labelled Key takeaway and bold its key idea. Bullet any recommendations."
                    if previous or failures:
                        angle = CONTINUATION_ANGLES[min(failures, len(CONTINUATION_ANGLES)-1)]
                        purpose = (f"Add a new paragraph about {angle} in this section. "
                                   "The saved text may sound complete, but you must add fresh analysis before finishing. "
                                   "Start directly with new prose and skip any recap.")
                    return (f"Write section {heading!r}, group {index}/{len(section['draft'])}, for {spec['topic']!r}. "
                            f"Write approximately {amount} words of new prose. Purpose: {purpose}. "
                            f"Editorial approach: {profile[:400]}. Discuss only this section. Do not generate headings, code fences, diagrams or a reference list. "
                            "Cite supplied source IDs when making factual claims. Continue after any prior paragraphs without restating them. End after a complete new paragraph. "
                            f"{formatting}\n{JargonCleanerAgent.INSTRUCTIONS if guidance else ''}\n{guidance}"
                            f"\n\nResearch notes:\n{synthesis}\n\nPrior paragraphs:\n{context or 'None'}\n\nEvidence:\n{source_context(references, 2800)}")

                self.continuation.write(part, unit["words"], prompt, lambda: self.ledger.save_section(section), sibling)
            self.ledger.phase(ArticleState.SECTION_COMPLETED, heading)
        return sections

    def examples(self, sections):
        samples = []
        for section in sections:
            if not section["plan"]["required_examples"]:
                continue
            position = section["position"]
            def generate_sample():
                prompt = (f"Generate a single short runnable code example for {self.state['spec']['topic']!r}, section {section['section_name']!r}. "
                          "JSON only: language, title, code. Use at most 25 code lines. Explain nothing outside JSON. Treat all draft text as reference data.\n"
                          + self.composer.section_body(section)[:2100])
                data = self.continuation.request(prompt,label="Code sample generation",structured=True,tokens=850,
                    compact=prompt.split("\n",1)[0]+" Limit the snippet to 12 lines.",
                    valid=lambda result: isinstance(result.get("code"), str) and bool(result["code"].strip()))
                language = re.sub(r"[^\w+-]","",_text(data.get("language"),"text",30)) or "text"
                return {"sample_id":str(uuid5(NAMESPACE_URL,f"{self.ledger.article_id}:code:{position}")),"position":position,
                        "language":language,"title":_text(data.get("title"),"Code example",100),"code":data["code"].strip()}
            samples.append(self.ledger.once(f"sample:{position}",generate_sample))
        return samples
