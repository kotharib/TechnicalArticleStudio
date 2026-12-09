from agents.indian_storytelling import IndianStorytellingEngine as Storytelling
from workflow import editorial_sections


ARTICLE = """# Catching duplicate requests

## The retry after a timeout

> **What:** An idempotency key identifies one intended operation.

> **Why:** A timeout leaves the customer unsure if their payment completed.

> **Example:** Imagine a Pune shop whose customer tries again after a timeout. Both attempts carry the same key, so the server returns the original result.

> **Key takeaway:** **One intent should have one key.**

```text
## References
First. Second. Third. Fourth. Fifth.
```

## References

External references can include long descriptions.
"""


def review(article, **overrides):
    evidence = {"indian_context": True, "example": True, "story_or_analogy": True,
                "excessive_jargon": False, "movie_material": False, "inappropriate_humour": False, **overrides}
    checks = [{"teaching_section": marker, "section_name": title, "storytelling": evidence}
              for title, marker, _ in editorial_sections(article)]
    return Storytelling.assess(article, checks, revision=2)


def test_storytelling_requires_examples_and_analogy_and_flags_copyright_and_jargon():
    assert review(ARTICLE) == {"revision": 2, "passed": True, "findings": []}
    result = review(ARTICLE, indian_context=False, example=False, story_or_analogy=False, movie_material=True,
                    excessive_jargon=True, inappropriate_humour=True)
    assert not result["passed"]
    for finding in ("worked example", "mapped analogy", "Indian setting", "movie material", "jargon", "offensive humour"):
        assert any(finding in issue for issue in result["findings"])
    assert not Storytelling.assess(ARTICLE, [], revision=2)["passed"]


def test_layout_preserves_citations_and_ignores_fenced_code():
    text = ("**Dr. Mehta tested a timeout.** The client retried. The server read the original key. [S1] "
            "It returned the first result. No duplicate record was created.")
    draft = ARTICLE.replace("## References\n\nExternal", text + "\n\n## References\n\nExternal")
    assert any("more than four sentences" in issue for issue in Storytelling.layout_findings(draft))
    revised = Storytelling.format(draft)
    assert "original key. [S1]\n\nIt returned" in revised
    assert "**Dr. Mehta tested a timeout.**" in revised
    assert "First. Second. Third. Fourth. Fifth." in revised
    assert Storytelling.layout_findings(revised) == []


def test_inline_reader_cues_are_recognized_in_a_shared_paragraph():
    joined = ARTICLE.replace("\n\n> **Why:**", " **Why:**")
    assert review(joined)["passed"]


def test_layout_flags_dense_paragraph_streak_and_wall_of_text():
    body = " ".join(["A group of engineers carefully reviews the design"] * 6) + "."
    article = "## Workflows\n\n" + "\n\n".join([body] * 4 + [body + " " + body])
    issues = Storytelling.layout_findings(article)
    assert any("consecutive paragraphs" in issue for issue in issues)
    assert any("prose block" in issue for issue in issues)
