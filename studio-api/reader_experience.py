"""Reader-focused Markdown composition, assessment, and revision proposals."""
import re
from collections import Counter
from itertools import batched

from markdown_it import MarkdownIt

import diagram_rendering


MD = MarkdownIt("commonmark", {"html": False}).enable("table")
SPECIAL_SECTIONS = {"contents", "references", "executive summary", "architecture diagram"}
MAX_PARAGRAPH = 45
CALL_OUT = re.compile(
    r"^(?:>\s*)?(?:\*\*)?(What|Why|Summary|Example|Key insight|Key takeaways?)(?::\*\*|\*\*\s*:|:|\*\*)\s*(.+)$", re.I
)
INLINE_CUE_BOUNDARY = re.compile(r"\s+(?=\*\*(?:What|Why|Summary|Example|Key insight|Key takeaways?):\*\*\s+)", re.I)
RECOMMENDATION = re.compile(r"^(?:\*\*)?Recommendations?(?::\*\*|\*\*\s*:|:)\s*(.+)$", re.I)
CITATION = re.compile(r"\[S\d+\]")
FORMATTING_GUIDANCE = (
    "Use paragraphs of two or three sentences, never more than four, preferably at most 45 words. Bold the statement "
    "of each major insight. Use bullet lists for recommendations and numbered lists for instructions. "
    "Use the exact inline labels **Summary:**, **What:**, **Why:**, **Example:**, and **Key takeaway:** when requested. "
    "Keep the meaning precise, with a concrete example that helps a beginner and a practical trade-off for an experienced reader."
)
REVIEW_GUIDANCE = (
    " Judge readability, storytelling, scannability (paragraphs, bullets and visual hierarchy), engagement potential, "
    "flow across ideas, and retention potential. Give higher scores only when the submitted text demonstrates those qualities."
)
IMPROVEMENTS = {
    "simplify": "Simplify sentences and define the concepts in plain language.",
    "stories": "Introduce a short, clearly hypothetical story with a goal and an obstacle that the technique resolves.",
    "examples": "Include a concrete worked example with an observable result. Label hypothetical details.",
    "analogies": "Add an everyday analogy and briefly explain where the comparison breaks.",
    "engagement": "Strengthen curiosity, practical stakes, and pragmatic takeaways.",
    "readability": "Shorten paragraphs and turn recommendations into a bulleted list.",
    "humanize": "Use a natural mentor voice, varied sentence lengths, and concrete language. Avoid invented personal experiences.",
    "visuals": "Suggest useful visual briefs with a placement and what readers would learn. Do not invent diagrams or image URLs.",
    "jargon": "Replace unnecessary jargon and explain unfamiliar acronyms on first use.",
    "humor": "Use occasional, light professional humor only where it helps understanding. Avoid stereotypes, mockery, and forced jokes.",
    "structure": "Organize ideas in a clear order, improve the transition between ideas, and use bullets for recommendations.",
    "visual_flow": "Introduce the idea a figure illustrates before referring to the figure. Make the transition concise.",
}
QUALITY_DIMENSIONS = ("readability", "storytelling", "engagement", "beginner_friendliness", "humanization")


def headings(markdown):
    tokens = MD.parse(markdown)
    return [(token.map[0], token.map[1], tokens[index+1].content)
            for index, token in enumerate(tokens) if token.type == "heading_open" and token.tag == "h2" and token.level == 0]


def major_sections(markdown):
    """Yield source spans for top-level H2 sections, excluding navigation and references."""
    sections = headings(markdown)
    for index, (start, body, title) in enumerate(sections):
        end = sections[index+1][0] if index+1 < len(sections) else len(markdown.splitlines())
        if title.casefold() not in SPECIAL_SECTIONS:
            yield start, body, end, title


def paragraphs(markdown):
    tokens = MD.parse(markdown)
    for index, token in enumerate(tokens):
        if token.type == "paragraph_open" and token.level == 0:
            yield *token.map, tokens[index+1]


def _paragraph_chunks(text):
    plain_without_citations = CITATION.sub("", text)
    if len(text.split()) <= MAX_PARAGRAPH or any(char in plain_without_citations for char in ("[", "`", "*", "<", "\\")):
        return [text]
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9“\"])", text)
    parts, current = [], ""
    for sentence in sentences:
        if current and len((current + " " + sentence).split()) > MAX_PARAGRAPH:
            parts.append(current)
            current = ""
        current = " ".join(filter(None, (current, sentence)))
    return [*parts, current]


def _callout(label, body):
    return f"> **{label[0].upper() + label[1:].lower()}:** {body}"


def section_labels(markdown):
    found = {}
    for token in MD.parse(markdown):
        if token.type == "inline":
            for line in token.content.splitlines():
                for cue in INLINE_CUE_BOUNDARY.split(line):
                    if match := CALL_OUT.fullmatch(cue):
                        found.setdefault(match[1].casefold(), match[2])
    return found


def missing_cues(markdown, *, labeled_example=False):
    labels = set(section_labels(markdown))
    if {"key takeaway", "key takeaways"} & labels:
        labels.add("key insight")
    if not labeled_example and any(token.type == "fence" for token in MD.parse(markdown)):
        labels.add("example")
    return [label for label in ("summary", "example", "key insight") if label not in labels]


def format_article(markdown, concepts=(), cues=None, *, extra_cues=()):
    """Convert reader cues to portable Markdown without rewriting facts or opaque blocks."""
    lines = markdown.splitlines()
    parts = list(major_sections(markdown))
    operations = []
    seen = set()
    keywords = [word.strip() for word in concepts if isinstance(word, str) and 3 <= len(word.strip()) <= 65
                and re.fullmatch(r"[\w .+-]+", word.strip())][:12]
    for _, start, end, title in parts:
        section = "\n".join(lines[start:end])
        for bg, ed, inline in paragraphs(section):
            text = inline.content
            raw_lines = text.splitlines()
            if any(CALL_OUT.fullmatch(line) for line in raw_lines):
                blocks = [_callout(*match.groups()) if (match := CALL_OUT.fullmatch(line)) else line for line in raw_lines]
                operations.append((start+bg, start+ed, "\n\n".join(blocks)))
                continue
            if recommendation := RECOMMENDATION.fullmatch(text):
                operations.append((start+bg, start+ed, "- " + recommendation[1]))
                continue
            children = inline.children or []
            if any(token.type not in {"text", "softbreak"} for token in children):
                continue
            formatted = []
            for part in _paragraph_chunks(text.replace("\n", " ")):
                for word in keywords:
                    key = word.casefold()
                    if key in seen:
                        continue
                    part, count = re.subn(r"(?<!\w)" + re.escape(word) + r"(?!\w)", lambda match: "**"+match[0]+"**",
                                          part, count=1, flags=re.I)
                    if count:
                        seen.add(key)
                        break
                formatted.append(part)
            operations.append((start+bg, start+ed, "\n\n".join(formatted)))
        additions = (cues or {}).get(title, {})
        missing = [*missing_cues(section, labeled_example=bool(extra_cues)),
                   *(label for label in extra_cues if label not in section_labels(section))]
        if parts[0][1] != start and "summary" in missing and additions.get("summary"):
            operations.append((start, start, "\n" + _callout("Summary", additions["summary"]) + "\n"))
            missing = [label for label in missing if label != "summary"]
        extra = [_callout("key takeaway", "**" + additions[label] + "**") if label == "key insight" and extra_cues
                 else _callout(label, additions[label]) for label in dict.fromkeys((*extra_cues, *missing))
                 if label in missing and additions.get(label)]
        if extra:
            operations.append((end, end, "\n" + "\n\n".join(extra) + "\n\n"))
    for start, end, text in sorted(operations, reverse=True):
        lines[start:end] = text.splitlines()
    return "\n".join(lines).rstrip()


class ReaderExperienceReviewer:
    @staticmethod
    def review(article, scores, media, diagrams):
        sections = []
        lines = article.splitlines()
        for _, start, end, title in major_sections(article):
            section = "\n".join(lines[start:end])
            missing = missing_cues(section)
            if missing:
                sections.append({"section": title, "missing": missing})
        prose = [token.content for _, _, token in paragraphs(article) if not token.content.startswith("![")]
        long_paragraphs = sum(len(text.split()) > MAX_PARAGRAPH for text in prose)
        inline_media = [item for item in media if item.get("image_url") and item["image_url"] in article and not item.get("platform")]
        roles = {item["asset_type"] for item in inline_media}
        present = {
            "hero": "hero" in roles,
            "supporting": bool(roles - {"hero", "summary_graphic", "executive_summary"}),
            "architecture_diagram": any(item["rendered_image_url"] in article for item in diagrams if item.get("rendered_image_url")),
            "summary_graphic": "summary_graphic" in roles,
        }
        total = sum(1 for _ in major_sections(article))
        measures = {key: scores[key] for key in ("readability", "storytelling", "engagement", "flow", "retention_potential")
                    if key in scores}
        measures.update(quality_report(scores))
        layout_score = round(100 * (1 - long_paragraphs / max(len(prose), 1)))
        structure_score = round(100 * (1 - len(sections)/total)) if total else 0
        measures["scannability"] = round((layout_score + structure_score + scores.get("scannability", layout_score))/3)
        illustrated = inline_media + [item for item in diagrams if item.get("rendered_image_url")
                                     and item["rendered_image_url"] in article]
        labelled = sum(bool((item.get("alt_text") or "").strip()) for item in illustrated)
        themes = {item["theme"] for item in inline_media if item.get("theme")}
        measures["visual_quality"] = round(
            75 * sum(present.values()) / len(present) +
            15 * labelled / max(len(illustrated), 1) +
            10 * (len(themes) == 1 and bool(inline_media))
        )
        findings = []
        if long_paragraphs:
            findings.append(f"Shorten {long_paragraphs} paragraphs above the {MAX_PARAGRAPH}-word guide.")
        if sections:
            findings.append("Add the missing summaries, examples, or key insights in the sections listed below.")
        if not total:
            findings.append("Organize the article under meaningful section headings.")
        missing_visuals = [label.replace("_", " ") for label, available in present.items() if not available]
        if missing_visuals:
            findings.append("Add or restore the following visuals: " + ", ".join(missing_visuals) + ".")
        if labelled < len(illustrated):
            findings.append("Provide descriptive alt text for every figure.")
        if len(themes) > 1:
            findings.append("Use the same visual theme across article graphics.")
        return {"scores": measures, "findings": findings, "missing_section_elements": sections,
                "visuals": present, "long_paragraphs": long_paragraphs}


def _markup(text):
    return Counter((token.type, token.content if token.type == "code_inline" else token.attrGet("href"))
                   for block in MD.parse(text) if block.type == "inline" for token in (block.children or [])
                   if token.type in {"link_open", "code_inline"})


def _safe_edit(original, suggested):
    if not isinstance(suggested, str) or not suggested.strip() or len(suggested) > max(len(original)*3, 450):
        return False
    if diagram_rendering.clean_markdown(suggested) != suggested or Counter(CITATION.findall(original)) != Counter(CITATION.findall(suggested)):
        return False
    if _markup(original) != _markup(suggested):
        return False
    return all(token.type in {"paragraph_open", "inline", "paragraph_close", "bullet_list_open", "bullet_list_close",
                              "list_item_open", "list_item_close", "blockquote_open", "blockquote_close"}
               and not any(child.type in {"image", "html_inline"} for child in (token.children or []))
               for token in MD.parse(suggested))


def quality_report(scores):
    report = {key: scores[key] for key in QUALITY_DIMENSIONS if key in scores}
    if len(report) == len(QUALITY_DIMENSIONS):
        report["overall_experience"] = round(sum(report.values()) / len(report))
    return report


def _move_opening_figures(markdown):
    lines = markdown.splitlines()
    for _, start, end, _ in reversed(list(major_sections(markdown))):
        section = "\n".join(lines[start:end])
        blocks = list(paragraphs(section))
        if len(blocks) < 2 or section.splitlines()[blocks[0][0]:blocks[0][1]] != [blocks[0][2].content]:
            continue
        first, last, image = blocks[0]
        prose_start, prose_end, prose = blocks[1]
        if (not image.children or len(image.children) != 1 or image.children[0].type != "image"
                or prose.content.startswith("![") or any(line.strip() for line in lines[start+last:start+prose_start])):
            continue
        figure = lines[start+first:start+last]
        lines[start+first:start+prose_end] = [*lines[start+prose_start:start+prose_end], "", *figure]
    return "\n".join(lines)


def improve(article, options, request, on_batch=None, *, voice="", add_summaries=False, storytelling=""):
    """Propose bounded edits to prose while preserving headings, links, images, code and references."""
    lines = article.splitlines()
    references = next((start for start, _, title in headings(article) if title.casefold() == "references"), len(lines))
    max_chars = 2100 if add_summaries else 1200
    targets = [(start, end, token.content) for start, end, token in paragraphs(article)
               if start < references and len(token.content.split()) >= 8 and len(token.content) <= max_chars
               and not token.content.startswith("![") and not CALL_OUT.match(token.content)
               and not any(child.type in {"image", "html_inline"} for child in token.children or [])]
    rules = " ".join(IMPROVEMENTS[key] for key in options if key != "visuals")
    if rules and storytelling:
        rules += " " + storytelling
    changes, suggestions = [], []
    if rules:
        batches = []
        for batch in batched(targets, 2):
            if sum(len(target[2]) for target in batch) > 2400:
                batches.extend((target,) for target in batch)
            else:
                batches.append(batch)
        for index_of_batch, batch in enumerate(batches):
            numbered = "\n\n".join(f"{index}: {text}" for index, (_, _, text) in enumerate(batch))
            brief = ("Return one JSON object keyed directly by the supplied number strings. Each value is the replacement "
                     "Markdown for that paragraph. Keep all claims, citations, links and inline code. Do not add headings, "
                     "HTML, images, or citations. Use stories and analogies only where they add something new. "
                     "Preserve technical depth and the existing voice. Label any new narrative or example as hypothetical "
                     "and ground it in what the prose already explains. Leave material you cannot safely improve as-is. "
                     + rules + (f" Voice preference: {voice!r}." if voice else "")
                     + (" Where helpful, close the revised block with a one-sentence takeaway." if add_summaries else "")
                     + "\n\n" + numbered)
            response = request(brief, label="Article improvement", structured=True, tokens=900)
            edits = response.get("edits", response)
            if isinstance(edits, dict):
                for index, (start, end, text) in enumerate(batch):
                    candidate = edits.get(str(index))
                    if _safe_edit(text, candidate) and candidate.strip() != text:
                        changes.append((start, end, candidate.strip()))
            if on_batch:
                on_batch(index_of_batch+1, len(batches))
    if "visuals" in options:
        outline = ", ".join(title for _, _, _, title in major_sections(article))
        brief = (IMPROVEMENTS["visuals"] + " Return JSON with suggestions, an array of at most four short strings."
                 + "\n\nSections: " + outline[:1200] + "\n\nArticle excerpt:\n" + article[:3500])
        items = request(brief, label="Visual suggestions", structured=True, tokens=550).get("suggestions")
        if isinstance(items, list):
            suggestions = [" ".join(item.split())[:280] for item in items[:4] if isinstance(item, str) and item.strip()]
    for start, end, content in reversed(changes):
        lines[start:end] = content.splitlines()
    revised = format_article("\n".join(lines)) if changes else article
    moved_figures = False
    if "visual_flow" in options:
        moved = _move_opening_figures(revised)
        moved_figures = moved.rstrip() != revised.rstrip()
        if moved_figures:
            revised = moved
    return {"article": revised, "visual_suggestions": suggestions, "changed_blocks": len(changes) + int(moved_figures)}
