from time import monotonic

from agents.indian_storytelling import IndianStorytellingEngine
from reader_experience import format_article, improve


class ImprovementProgress:
    """Report completed work and estimate remaining time from observed model work."""

    def __init__(self, publish, stages):
        self.publish = publish
        self.stages = stages
        self.started = monotonic()
        self.label = stages[0]
        self.measured = False

    def update(self, label, completed=0, total=1):
        self.label = label
        fraction = (self.stages.index(label) + completed / max(total, 1)) / len(self.stages)
        percent = min(99, int(fraction * 100))
        eta = None
        if self.measured and percent >= 20:
            eta = round((monotonic() - self.started) * (1 - fraction) / fraction)
        if self.publish({"step": label, "percentage": percent, "eta_seconds": eta, "steps": [*self.stages, "Complete"]}) is False:
            raise ImprovementSuperseded

    def batch(self, completed, total):
        self.measured = True
        self.update(self.label, completed, total)


class ImprovementSuperseded(Exception):
    pass


class HumanizationAgent:
    AUTOMATIC = ("humanize", "simplify", "jargon", "readability", "structure", "analogies", "stories", "examples")
    ANALYSE = "Analysing Article"
    DETECT = "Detecting Improvements"
    REVIEW = "Editorial Review"
    GROUPS = (
        ("Adding Stories", {"stories", "analogies"}),
        ("Adding Examples", {"examples"}),
        ("Improving Readability", {"simplify", "jargon", "readability", "structure", "visuals", "visual_flow"}),
        ("Humanizing Content", {"humanize", "humor", "engagement"}),
    )

    def __init__(self, request, voice=""):
        self.request = request
        self.voice = voice

    @staticmethod
    def reviewed_humanization(scores):
        """A human-written or edited draft can pass an assessment without a forced rewrite."""
        if scores.get("humanization", 0) >= 90:
            return {"completed": True, "method": "editorial_assessment"}
        return None

    def automatic(self, article, publish, humor=False):
        step = "Humanizing Content"
        progress = ImprovementProgress(publish, [step])
        progress.update(step)
        selected = (*self.AUTOMATIC, "humor") if humor else self.AUTOMATIC
        revised = improve(format_article(article), selected, self.request, progress.batch, voice=self.voice, add_summaries=True,
                          storytelling=IndianStorytellingEngine.CONTEXT +
                          " Preserve existing Indian settings and bold insights. Keep every paragraph under five sentences.")
        revised["article"] = IndianStorytellingEngine.format(revised["article"])
        return revised

    def proposal(self, article, selected, publish, review):
        groups = [(name, [key for key in selected if key in keys]) for name, keys in self.GROUPS if keys.intersection(selected)]
        progress = ImprovementProgress(publish, [self.ANALYSE, self.DETECT, *(name for name, _ in groups), self.REVIEW])
        progress.update(self.ANALYSE)
        article = article.strip()
        progress.update(self.DETECT)
        current, changes, suggestions = article, 0, []
        for name, options in groups:
            progress.update(name)
            guidance = IndianStorytellingEngine.CONTEXT if set(options) & {"stories", "examples", "analogies", "humor"} else ""
            proposal = improve(current, options, self.request, progress.batch, voice=self.voice, storytelling=guidance)
            current = proposal["article"]
            changes += proposal["changed_blocks"]
            suggestions.extend(proposal["visual_suggestions"])
        progress.update(self.REVIEW)
        assessment = review(current, progress.batch)
        return {"article": current, "visual_suggestions": suggestions, "changed_blocks": changes if current != article else 0,
                "quality_report": assessment, "progress": {"step": "Complete", "percentage": 100,
                "eta_seconds": 0, "steps": [*progress.stages, "Complete"]}}
