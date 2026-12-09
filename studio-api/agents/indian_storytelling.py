"""Writing guidance and editorial checks for Indian technical storytelling."""

import re
from collections import Counter, defaultdict

import reader_experience as reader


class IndianStorytellingEngine:
    CONTEXT = (
        "Choose a believable Indian setting that fits the technical idea: an IT team, startup, bank, online retailer, "
        "cricket match, local train or bus, family situation, or everyday errand. Use enough detail to make the decision "
        "recognizable, and explain unfamiliar local terms. Label fictional cases as hypothetical; never invent claims "
        "about real organizations or people. Avoid examples that rely on sensitive personal identifiers or misrepresent "
        "local practices. Build an original scene with curiosity, stakes, a setback and a resolution. "
        "Never quote a movie or reproduce or imitate its dialogue, script, or scenes. When humour is enabled, use an "
        "occasional original observation about technology or work; leave out forced jokes, stereotypes and mockery."
    )
    FORMAT = (
        "Write like a skilled mentor. Prefer two or three sentences per paragraph and never exceed four. "
        "Keep paragraphs short in words too. Bold each major insight itself, not only its label. "
        "Use bullet lists for recommendations, numbered lists for sequences, and a short Summary callout. "
        "In each teaching section, put **What:** and **Why:** in separate blocks, show a concrete **Example:**, "
        "and close with a **Key takeaway:**. Give each concept a story or a precise analogy and explain how it maps to "
        "the technology. Define technical jargon on first use. An incidental local name does not make an example relatable."
    )
    REVIEW = (
        ' Include a "storytelling" object in the returned JSON using these exact keys and JSON booleans: '
        '{"indian_context": false, "example": false, "story_or_analogy": false, "excessive_jargon": false, '
        '"movie_material": false, "inappropriate_humour": false}. Set each independently from evidence in the excerpt. '
        '"indian_context" checks for a concrete Indian setting; "example" checks for a worked example with an observable '
        'decision or outcome; "story_or_analogy" checks for a meaningful scene with stakes or a clearly mapped analogy. '
        'The other three flags identify dense unexplained jargon, recognizable movie dialogue/quotes/script, and forced '
        'or offensive humour respectively. Evaluate these flags separately from technical accuracy. Omitted humour is acceptable.'
    )
    RISKS = {
        "excessive_jargon": "Define or replace dense unexplained jargon.",
        "movie_material": "Replace recognizable movie material with an original story.",
        "inappropriate_humour": "Remove forced, distracting, or offensive humour.",
    }
    REQUIRED_CUES = (("what",), ("why",), ("example",), ("key takeaway", "key takeaways", "key insight"))
    EXTRA_CUES = ("what", "why")
    MAX_SENTENCES = 4
    LONG_PARAGRAPH = 45
    WALL_OF_TEXT = 90

    # Split on likely sentence boundaries while keeping initials, common abbreviations, and decimal points intact.
    BOUNDARY = re.compile(r"""[.!?]+["”’')\]*_`]*(?:[ \t]*\[S\d+\])*(?:\s+|$)""")
    ABBREVIATION = re.compile(r"(?:\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr|vs|approx|e\.g|i\.e)|\b[A-Z])\.$")

    @classmethod
    def sentences(cls, text):
        start = 0
        for match in cls.BOUNDARY.finditer(text):
            end = match.end()
            if cls.ABBREVIATION.search(text[:match.start() + 1]):
                continue
            if sentence := text[start:end].strip():
                yield sentence
            start = end
        if tail := text[start:].strip():
            yield tail

    @classmethod
    def format(cls, article):
        """Split prose at sentence boundaries when the split preserves inline Markdown."""
        lines = article.splitlines()
        reference = next((start for start, _, title in reader.headings(article)
                          if title.casefold() == "references"), len(lines))
        for start, end, inline in reversed(list(reader.paragraphs(article))):
            if start >= reference or any(child.type in {"image", "html_inline"} for child in inline.children or []):
                continue
            sentences = list(cls.sentences(inline.content))
            if len(sentences) <= cls.MAX_SENTENCES:
                continue
            split = [" ".join(sentences[offset:offset + 3]) for offset in range(0, len(sentences), 3)]
            candidate = "\n\n".join(split)
            blocks = list(reader.paragraphs(candidate))
            if len(blocks) == len(split) and cls.inline_markup([inline]) == cls.inline_markup([item[2] for item in blocks]):
                lines[start:end] = candidate.splitlines()
        return "\n".join(lines)

    @staticmethod
    def inline_markup(tokens):
        return [(child.type, child.content, child.attrs) for token in tokens for child in token.children or []
                if child.type not in {"text", "softbreak"}]

    @classmethod
    def assess(cls, article, checks, revision):
        findings = []
        by_section = defaultdict(list)
        for item in checks:
            if item.get("teaching_section") is not None:
                by_section[item["teaching_section"]].append(item.get("storytelling"))

        lines = article.splitlines()
        sections = list(reader.major_sections(article))
        if not sections:
            findings.append("Add at least one teaching section with a meaningful heading.")
        for heading_line, start, end, title in sections:
            body = "\n".join(lines[start:end])
            labels = reader.section_labels(body)
            missing = [choices[0] for choices in cls.REQUIRED_CUES if not any(label in labels for label in choices)]
            if missing:
                findings.append(f"{title} needs these reader cues: {', '.join(missing)}.")
            if not cls.has_bold_insight(body):
                findings.append(f"{title} needs a bolded insight that states what readers should remember.")
            evidence = by_section[heading_line]
            if not evidence or any(not isinstance(item, dict) or any(type(item.get(key)) is not bool for key in cls.RISKS)
                                   for item in evidence):
                findings.append(f"The storytelling review of {title} is incomplete. Run the quality check again.")
            assessed = [item for item in evidence if isinstance(item, dict)]
            if not any(item.get("example") is True for item in assessed):
                findings.append(f"{title} needs a concrete worked example.")
            if not any(item.get("story_or_analogy") is True for item in assessed):
                findings.append(f"{title} needs a relatable story or a clearly mapped analogy.")
        reviews = [item.get("storytelling") for item in checks if isinstance(item.get("storytelling"), dict)]
        if not any(item.get("indian_context") is True for item in reviews):
            findings.append("Ground at least one worked example in a recognizable Indian setting.")
        for item in checks:
            evidence = item.get("storytelling")
            if isinstance(evidence, dict):
                for key, message in cls.RISKS.items():
                    if evidence.get(key) is True:
                        findings.append(f"{item.get('section_name', 'Article')}: {message}")
        findings.extend(cls.layout_findings(article))
        return {"revision": revision, "passed": not findings, "findings": list(dict.fromkeys(findings))}

    @staticmethod
    def has_bold_insight(body):
        for token in reader.MD.parse(body):
            children = token.children or []
            for index, child in enumerate(children):
                if child.type == "strong_open" and index + 1 < len(children):
                    text = children[index + 1].content
                    if len(text.split()) >= 3 and text.strip(": ").casefold() != "key takeaway":
                        return True
        return False

    @classmethod
    def layout_findings(cls, article):
        lines = article.splitlines()
        headings = reader.headings(article)
        findings = []
        for index, (start, end, title) in enumerate([(0, 0, "Opening"), *headings]):
            if title.casefold() in {"contents", "references"}:
                continue
            stop = headings[index][0] if index < len(headings) else len(lines)
            tokens = reader.MD.parse("\n".join(lines[end:stop]))
            counts = Counter()
            streak = 0
            for position, token in enumerate(tokens):
                if token.type in {"fence", "code_block", "heading_open", "bullet_list_open", "ordered_list_open"}:
                    streak = 0
                if token.type != "paragraph_open":
                    continue
                children = tokens[position + 1].children or []
                text = "".join(child.content if child.type in {"text", "code_inline"} else " "
                               if child.type in {"softbreak", "hardbreak"} else "" for child in children)
                words = len(text.split())
                streak = streak + 1 if words > cls.LONG_PARAGRAPH else 0
                counts["sentences"] += len(list(cls.sentences(text))) > cls.MAX_SENTENCES
                counts["walls"] += words > cls.WALL_OF_TEXT
                counts["streaks"] += streak == 5
            if counts["sentences"]:
                findings.append(f"{title} has {counts['sentences']} paragraph(s) with more than four sentences.")
            if counts["walls"]:
                findings.append(f"{title} has {counts['walls']} prose block(s) over {cls.WALL_OF_TEXT} words.")
            if counts["streaks"]:
                findings.append(f"{title} has more than four consecutive paragraphs over {cls.LONG_PARAGRAPH} words.")
        return findings
