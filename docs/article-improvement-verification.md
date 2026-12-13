# Article Improvement Engine 2.0

## Root-cause investigation

The existing button called `POST /v1/jobs/{id}/improve` correctly. It supplied the current revision and selected options; the backend loaded the canonical article from the database. The preview and apply endpoints were revision-scoped. Applying already used an article transaction, preserved article history, cleared approval, and invalidated frontend queries.

The visible-change failures were elsewhere:

| Finding | Correction |
| --- | --- |
| The dialog defaulted to only `readability`. | Complete is now the default mode, with Quick, Deep, Visual, and Practical choices. |
| Preset improvement repeatedly processed paragraph groups without a section-level plan. | The orchestrator records findings, reasons, actions, tools, and validation requirements before executing targeted changes. |
| Paragraphs longer than the preset character limit were silently omitted. | Plain prose is split through the existing formatter before Copilot editing. Oversized blocks that cannot safely be split produce an explicit failure. |
| The visual option only generated suggestions. | Visual actions now invoke the existing diagram preview/rendering and visual storyboard services. |
| Unchanged output was always stored as `ready`. | Actual section diffs determine `SUCCESS`, `PARTIAL`, `NO_CHANGES`, or `FAILED`. |
| Empty or malformed revised Markdown could be treated as no change. | Empty/malformed edit responses fail explicitly and enter bounded retry handling. |
| The dialog showed only the proposed prose, using old asset metadata. | It now shows original/revised sections, added/removed text, formatting counters, and current preview assets. |
| Reading some drafts appended an architecture placeholder absent from the stored article. | Ordinary draft reads no longer create synthetic diagram sections. Legacy diagram source rendering is retained. |
| Failed improvement jobs had no persisted section recovery. | Completed sections are checkpointed, resumable, and invalidated when their original text changes. |
| A local restart left a running preview waiting for a worker that no longer existed. | Startup marks interrupted local improvements failed with a resume notice, preserving checkpoints. |
| Cache invalidation could fail after a successful save without a precise message. | The UI distinguishes a saved revision from a failed refresh, disables repeated application, and offers a refresh retry. |
| Live model responses sometimes omitted usable quality scores. | Missing before/after scores now produce an explicit partial-validation result; configured minimum thresholds still reject an unscored proposal. |

## Implemented workflow

`ArticleImprovementOrchestrator` uses the existing worker queue and stores preview state with the current article. It analyses section structure, paragraphs, repetition, jargon/acronyms, examples, stories, takeaways, headings, technical-diagram opportunities, and existing visual metadata. Diagram reviews inspect the existing component graph against its section. Image reviews inspect captions/descriptions and saved brand consistency.

Prose actions reuse `ArticleCopilotAgent` and its fact/citation checks. Formatting and heading changes reuse the Markdown formatter and `DocumentEditorAgent`. Visual actions reuse Architecture Diagram Studio and `VisualStoryboardAgent`; practical actions reuse `PracticalLabAgent`. Humanization agents, Qdrant, rendering engines, source editors, publishing services, and the existing Copilot commands remain in place.

Plans include target, action, reason, expected change, required tools, and validation requirements. New diagrams retain Mermaid/Draw.io editable source and SVG/PNG assets. Asset creation is immutable; a failed replacement leaves the original article and image intact. Successful previews reference the new asset without modifying the saved article until acceptance.

Changes are accepted as complete sections so individual selections cannot break Markdown fences or separate an image from its section. Cross-section structural changes are grouped atomically. Applying verifies the revision and attempt, checks asset ownership and availability inside the article transaction, saves the old version, writes the accepted text, refreshes diagram metadata, and clears approval. The version note records the attempt, mode, and accepted change IDs.

The improvement dialog and broad Copilot instructions share the orchestrator. Specific diagram conversions, structural commands, lab generation, and channel-copy commands continue through their existing specialized services. Progress uses completed work, elapsed time, and measured estimates; it is not driven by an animation timer.

## Modified files

- `studio-api/article_improvement.py`: orchestrator, policy, findings, plans, checkpoint recovery, comparison, selection, and validation.
- `studio-api/app.py`: mode/settings endpoints, resume/regenerate/reject handling, preview serialization, and selective apply.
- `studio-api/workflow.py`: orchestration routing, explicit final outcomes, guarded progress saves, and error reporting.
- `studio-api/article_library.py`: transactional selective application, asset validation/metadata, and version notes.
- `studio-api/agents/article_copilot.py`: reject empty or malformed revised Markdown.
- `studio-api/diagram_rendering.py`: prevent synthetic diagram insertion during ordinary draft reads.
- `studio/components/article-tools.tsx`: modes, comparison, selection, regeneration, recovery, and refresh-failure UI.
- `studio/components/article-copilot.tsx`: no-change outcomes, current preview assets, and refresh-failure UI.
- `studio/components/provider-administration.tsx`: Article Improvement settings.
- `studio/app/api/studio/[...path]/route.ts`: improvement-settings proxy support.
- `studio-api/tests/test_article_improvement.py`, `test_improvement_browser.py`, and `test_reader_experience.py`: regression coverage.
- `README.md` and this report: workflow documentation and verification evidence.

## Validation scope

Backend tests exercise preview generation, no-change detection, empty output, partial failures, resume, regeneration safety, selective application, current-revision checks, article versions, Mermaid/Draw.io source and asset preservation, image replacement, practical lab syntax validation, quality regression rejection, tenant ownership, startup recovery, and late-worker rejection.

Browser tests use the built Next.js frontend, headless installed Chrome, an isolated SQLite database, and the real FastAPI application through an in-process test client. Model replies are controlled for deterministic assertions. They verify the actual Improve Article button, request payload, rendered before/after text and diagrams, selection, persistence, refreshed article, and reload behavior. This setup does not test the production HTTP proxy or live SSO.

Verification on 13 December 2026:

- Full backend suite: **93 passed, 5 skipped**. Skips covered the two then-existing opt-in browser tests and three external infrastructure tests.
- Subsequent recovery/malformed-response/ownership/heading checks, together with reader-experience and Copilot tests: **29 passed**.
- Final improvement-engine suite after opening-visual, selective-regeneration, and missing-score fixes: **22 passed**.
- Built frontend browser suite, including the added save-success/refresh-failure scenario: **3 passed**.
- Next.js production build and TypeScript checks passed.

The installed local model (`gemma4:e4b`, CPU) also generated a real Quick preview in 414 seconds. It split a dense paragraph and introduced a bold-labelled responsibility list while retaining the outbox explanation. The normal frontend HTTP proxy loaded this preview successfully. This was an isolated verification draft; no live preview was applied or published. The model returned no usable quality scores, which exposed the missing-score handling corrected in this change. Resuming that preview with the final backend reused the completed section and finished in 46 seconds with `PARTIAL` and an explicit unavailable-quality-comparison message. Deterministic tests provide the failure/recovery assertions; the live run does not establish general factual accuracy or a quality-score increase.

Screenshots: [section comparison](verification/improvement-engine/improvement-preview.png), [saved article](verification/improvement-engine/improvement-applied.png), [Draw.io comparison](verification/improvement-engine/diagram-before-after.png), [live validation status](verification/improvement-engine/live-model-status.png), and [live local-model preview](verification/improvement-engine/live-model-preview.png).

## Practical limits

- Quality scores are model assessments. The preview shows measurements actually returned; it does not promise a higher score or prove factual correctness.
- New Python and JSON code receives syntax checks; other languages retain the existing unsupported-validation status. Generated labs are not executed and remain labelled `NOT EXECUTION-VERIFIED`.
- Image relevance checking uses metadata and the existing renderer. It is not a general visual-understanding model or an external image-generation service.
- The existing Mermaid/Draw.io renderer supports its established constrained formats and shapes. This work does not add a second renderer.
- Sections containing oversized Markdown that cannot safely be split are retained with an explicit failure rather than truncated.
- Action retries are bounded by the improvement policy; the existing model transport/continuation layer also retains its own bounded retries.
- Required preview acceptance and actual-change verification cannot be disabled. Publication still requires the normal editorial checks for the new revision.
