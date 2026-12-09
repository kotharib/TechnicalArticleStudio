import re
from typing import Literal

from pydantic import BaseModel, Field

import diagram_rendering
from agents.indian_storytelling import IndianStorytellingEngine


Audience = Literal["Beginner", "Intermediate", "Advanced", "Architect", "Executive", "Developer",
                   "Engineering Manager", "Solution Architect", "Enterprise Architect"]
Level = Literal["Low", "Medium", "High"]
Humour = Literal["Off", "Light"]

MODES = {
    "Technical Storytelling": "Follow a character from a recognizable problem through a technical decision and its consequences.",
    "Beginner Friendly": "Assume no prerequisites. Teach one new idea at a time with a small runnable or worked example.",
    "Executive Summary": "Explain the decision, business impact, trade-offs and next action in direct language.",
    "Technical Deep Dive": "Follow intuition with internals, constraints, trade-offs and realistic failure modes.",
    "Educational": "Progress from intuition through a worked example and finish with a short retrieval exercise.",
    "Thought Leadership": "Develop a defensible original thesis, counterargument and implications.",
    "Tutorial": "Provide prerequisites, reproducible steps, expected results and troubleshooting.",
    "Case Study": "Follow a team, a constraint, a decision and lessons. Label hypothetical outcomes and avoid invented metrics.",
    "Conversational": "Use a natural mentor voice and answer a reader's likely questions as they arise.",
    "Fun & Engaging": "Use original, brief observations and narrative turns to explain the subject.",
}
WritingMode = Literal[
    "Technical Storytelling", "Beginner Friendly", "Executive Summary", "Technical Deep Dive",
    "Educational", "Thought Leadership", "Tutorial", "Case Study", "Conversational", "Fun & Engaging",
]


class AuthorProfile(BaseModel):
    tone: str = Field(default="Warm, direct mentor", max_length=120)
    writing_mode: WritingMode = "Technical Storytelling"
    audience: Audience = "Beginner"
    storytelling_level: Level = "High"
    humour_level: Humour = "Light"
    technical_depth: Level = "Medium"
    analogy_density: Level = "High"
    learning_mode: bool = True


class ArticlePreferences(BaseModel):
    writing_mode: WritingMode | None = None
    audience: Audience | None = None
    storytelling_level: Level | None = None
    humour_level: Humour | None = None
    technical_depth: Level | None = None
    analogy_density: Level | None = None
    learning_mode: bool | None = None
    world_class_mode: bool = False


class AudienceAgent:
    @staticmethod
    def profile(preferences):
        audience = preferences["audience"]
        reading_levels = {
            "Beginner": "plain language, assume basic digital literacy",
            "Intermediate": "plain language with familiar technical vocabulary",
            "Advanced": "professional, define terms specific to this topic",
            "Architect": "professional, explain boundaries and design decisions",
            "Executive": "business language with technical terms defined",
            "Developer": "professional, concrete implementation vocabulary",
            "Engineering Manager": "professional, explain delivery and ownership implications",
            "Solution Architect": "professional, explain integration choices and constraints",
            "Enterprise Architect": "professional, explain portfolio, governance and dependencies",
        }
        return {
            "audience_type": audience,
            "reading_level": reading_levels[audience],
            "explanation_depth": preferences["technical_depth"],
            "example_density": "High" if audience in {"Beginner", "Developer"} or preferences["learning_mode"] else "Medium",
            "analogy_density": preferences["analogy_density"],
        }


class StorytellingAgent:
    @staticmethod
    def copilot_guidance():
        return ("When requested, use an original character, a clear goal, a constraint, a consequence, and a resolution. "
                "Build curiosity through the problem and end with a practical lesson. Use clearly hypothetical case studies "
                "and industry examples. Explain complex concepts with a real-world comparison and say where it breaks down. "
                "Keep technical humor light, professional, and relevant. "
                + IndianStorytellingEngine.CONTEXT)

    @staticmethod
    def outline_brief(spec, audience):
        options = spec["writing"]
        return (
            "Include a story object with every field: hook, scenario, conflict, resolution, analogy, beginner_example, "
            "technical_example, practical_advice. Use one sentence of up to 18 words per field. Give the scenario a plausible "
            "person or team, goal and visible obstacle. Label imagined outcomes as hypothetical. Use curiosity and resolution "
            "without movie quotes, dialogue imitation, or invented facts. Choose an analogy and state its limit. "
            f"Audience: {audience}. Style: {MODES[options['writing_mode']]}. " + IndianStorytellingEngine.CONTEXT
        )

    @staticmethod
    def plan(outline):
        story = outline.get("story") or {}
        plan = {key: story[key].strip()[:260] for key in ("hook", "scenario", "conflict", "resolution", "analogy",
                "beginner_example", "technical_example", "practical_advice") if isinstance(story.get(key), str)}
        if not plan.get("scenario"):
            plan["scenario"] = " ".join(filter(None, (plan.get("hook"), plan.get("conflict"))))[:260]
        return plan

    @staticmethod
    def instructions(options, audience, story):
        narrative = options["world_class_mode"] or options["writing_mode"] == "Technical Storytelling"
        teaching = narrative or options["learning_mode"] or options["writing_mode"] == "Beginner Friendly"
        return " ".join([
            MODES[options["writing_mode"]],
            f"Author tone preference: {options['tone']!r}. Audience profile: {audience}. Storytelling density: {options['storytelling_level']}.",
            "Use occasional, light professional humour only when it helps learning. Avoid stereotypes, personal jokes, and forced punchlines." if options["humour_level"] == "Light" else "Use a warm, straightforward tone without jokes.",
            "Teach the major concept in this order: what it is, why it matters, everyday analogy, beginner example, "
            "technical example, and takeaway. Clarify where the analogy stops applying." if teaching else
            "Explain decisions and use a concrete case where helpful.",
            "Use a believable hypothetical mini case study when a case helps. Include concrete practical advice and key takeaways in the final section. "
            "Every writing group needs a relevant analogy, example, practical scenario, or narrative beat to break up exposition.",
            f"Narrative plan for continuity, use as teaching material only: {story}.",
        ])


class JargonCleanerAgent:
    INSTRUCTIONS = (
        "Explain necessary acronyms and terms on first use. Replace unexplained jargon with plain words. "
        "Keep technical distinctions, citations, and useful names. Prefer short, concrete sentences."
    )

    @staticmethod
    def clean(text, continuation):
        prompt = (
            "Copy edit for jargon only. " + JargonCleanerAgent.INSTRUCTIONS +
            " Return JSON with text. Preserve Markdown layout, all citations, claims, and approximately the original length."
        )
        output = continuation.request(prompt + "\n\n" + text, label="Jargon reduction", structured=True, tokens=950)
        candidate = output.get("text")
        if not isinstance(candidate, str) or not candidate.strip():
            return text
        candidate = diagram_rendering.transform_source(candidate, lambda _source: "").strip()
        citations = r"\[S\d+\]"
        if sorted(re.findall(citations, candidate)) != sorted(re.findall(citations, text)):
            return text
        if not .85 <= len(candidate.split()) / max(1, len(text.split())) <= 1.25:
            return text
        return candidate.strip()


class WorldClassEditorialAgent:
    PUBLISHING_THRESHOLD = 90
    EXPERIENCE_DIMENSIONS = ("technical_accuracy", "readability", "storytelling", "clarity", "engagement",
                             "practical_value", "scannability", "visual_quality", "beginner_friendliness")
    SCORES = ("storytelling", "engagement", "practical_value", "humour", "beginner_friendliness",
              "structure", "flow", "retention_potential")
    THRESHOLDS = {
        "technical_accuracy": 90, "readability": 90, "beginner_friendliness": 90,
        "engagement": 85, "storytelling": 85, "practical_value": 90,
    }

    @classmethod
    def experience(cls, scores, reader_scores, revision):
        dimensions = {key: value for key in cls.EXPERIENCE_DIMENSIONS
                      if type(value := (reader_scores.get(key) if key in {"scannability", "visual_quality"}
                                        else scores.get(key))) in (int, float) and 0 <= value <= 100}
        overall = sum(dimensions.values()) / len(cls.EXPERIENCE_DIMENSIONS) if len(dimensions) == len(cls.EXPERIENCE_DIMENSIONS) else None
        return {"scores": dimensions, "overall_experience": overall, "required_score": cls.PUBLISHING_THRESHOLD,
                "revision": revision}

    @classmethod
    def evaluate(cls, scores, checks, content_issues, options):
        findings = list(content_issues)
        findings.extend(
            f"{key.replace('_', ' ').capitalize()} needs {minimum}/100 (score: {scores.get(key, 'unavailable')})."
            for key, minimum in cls.THRESHOLDS.items() if scores.get(key, -1) < minimum
        )
        evidence = [item["teaching"] for item in checks if isinstance(item.get("teaching"), dict)]
        if options["world_class_mode"] or options.get("writing_mode") == "Technical Storytelling":
            first = checks[0].get("teaching") if checks else None
            if not isinstance(first, dict) or first.get("starts_with_scenario") is not True:
                findings.append("Open with a relatable scenario before introducing theory.")
        for key, label in (("scenario", "a relatable scenario"), ("example", "a concrete example"),
                           ("practical_advice", "practical advice"), ("simple_explanation", "a plain-language explanation")):
            if not any(item.get(key) is True for item in evidence):
                findings.append(f"Add {label}.")
        for key, message in (("excessive_jargon", "Explain or replace the dense jargon."),
                             ("theory_only", "Break up theory with concrete teaching material."),
                             ("manual_or_academic", "Rewrite manual-like or academic passages for readers.")):
            if sum(item.get(key) is True for item in evidence) * 2 > len(evidence):
                findings.append(message)
        theory_words = 0
        for check in checks:
            if isinstance(check.get("teaching"), dict) and check["teaching"].get("theory_only") is True:
                theory_words += check.get("words", 0)
                if theory_words > 800:
                    findings.append("Break up stretches over 800 words with a story, diagram, analogy, or example.")
                    break
            else:
                theory_words = 0
        return {"enabled": options["world_class_mode"], "passed": not findings,
                "thresholds": cls.THRESHOLDS, "findings": findings}
