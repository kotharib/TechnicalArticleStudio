# Technical Content Studio

An editorial workspace for technical research, Markdown drafting, evidence review, channel copy, publishing, and engagement feedback. The Next.js frontend talks to FastAPI through a same-origin proxy. LangGraph, built on LangChain, runs the editorial workflow and drafts long articles section by section.

## Architecture Diagram Studio

New articles default to **Automatic** diagram generation. The outline planner identifies useful section diagrams before drafting. Each planned diagram is built from the section text, validated and rendered into SVG and PNG before editorial review. RAG pipelines and agent workflows normally use Mermaid. Azure deployments and network architectures normally use Draw.io. In **New article / Diagram generation**, select a specific format or **Disabled** to override automatic format selection.

In **Administration / Article Generation / Diagram Settings**, admins can configure automation, format availability and preference, required architecture diagrams, pre-completion checks, brand styling, manual editing, retries and publication blocking. New runs retain their generation policy. **Article Studio / Section diagrams** shows each planned section, format and outcome. A failed diagram leaves the draft available for repair, and policy can block approval and delivery. Storyboard illustrations are separate assets.

Open a generated article in **Article Studio** and choose **Architecture Diagram Studio** with an Editor or Admin account.

1. Select an existing diagram to replace, or choose **Insert new diagram**.
2. Choose **Auto select**, **Mermaid**, or **Draw.io**. Enter the architecture or flow to illustrate and select **Generate diagram**. To convert a saved diagram without asking the model to redesign it, select the desired format and choose **Preview existing diagram**.
3. Inspect the preview or choose **Improve layout**. The preview includes SVG and PNG downloads.
4. To edit the source, expand **Edit or download source** and enter the configured editor key. The backend environment setting is `STUDIO_DIAGRAM_EDITOR_KEY` (at least 16 characters). For Draw.io, choose **Open Draw.io editor**, edit the diagram and save it back to Studio. Opening the editor loads diagrams.net and sends it the selected diagram. **Download source** saves a `.drawio` or `.mmd` file.
5. Select **Preview source edits** after editing, then **Insert into article** or **Replace existing diagram**. Use article version history to restore an earlier revision.

Article Copilot also accepts instructions such as "Convert this diagram to Draw.io" or "Create a RAG pipeline diagram." Select a section when an article contains several diagrams. Readers see the rendered image and caption. The editable formats cover plain labeled components and directed connectors, plus participant/message sequences in Mermaid.

## Local development

Start Ollama and ensure the configured model is installed. Run these in separate terminals with Python 3.12+ and Node.js 20.9+:

```powershell
cd studio-api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path ..\.studio-api-key)) {
    .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))" |
        Set-Content ..\.studio-api-key -Encoding ascii
}
$env:STUDIO_API_KEY = (Get-Content ..\.studio-api-key -Raw).Trim()
.\.venv\Scripts\python.exe -m uvicorn app:app --port 8000
```

```powershell
cd studio
$env:STUDIO_API_KEY = (Get-Content ..\.studio-api-key -Raw).Trim()
npm.cmd ci
npm.cmd run dev
```

Open `http://localhost:3001`. API documentation is at `http://127.0.0.1:8000/docs`. Local mode uses SQLite and a single in-process worker. Set `STUDIO_MODEL` to choose an installed Ollama model; the default is `gemma4:e4b`. Set `BRAVE_SEARCH_API_KEY` for topic-specific discovery, or provide authoritative reference URLs on a run. Keep local mode on loopback.

To enable Crawl4AI locally, install `requirements-crawl.txt` instead of `requirements.txt`. The container includes Crawl4AI. Extraction runs on downloaded, allowlisted HTML with Trafilatura and BeautifulSoup as fallbacks.

## Production services

Create `.studio.env` from `.studio.env.example`. Set a randomly generated internal API key of at least 32 characters, a URL-safe PostgreSQL password, the HTTPS Studio origin, and your identity provider credentials. With Docker and Ollama available, run:

```powershell
docker compose --env-file .studio.env up --build
```

Expose the web container at the configured HTTPS origin. Compose runs PostgreSQL, Redis, Qdrant, FastAPI, Next.js, a Celery worker, and a scheduler. Qdrant namespaces include the embedding model and vector size.

Production requires SSO. Use the same database, queue, vector, and publishing settings for the API, worker, and scheduler.

For Azure, build and push both images, provision a Container Apps environment and PostgreSQL, Redis, Qdrant, and Ollama endpoints, then supply endpoints and secrets to `infra/container-apps.bicep`. The API uses internal ingress. Configure `APPLICATIONINSIGHTS_CONNECTION_STRING` or `OTEL_EXPORTER_OTLP_ENDPOINT` for telemetry. Validate the template with your Azure configuration before deployment.

## Single sign-on and roles

See the [Administration and provider setup guide](docs/administration-and-provider-setup.md) for step-by-step instructions on finding credentials in LinkedIn and other provider portals and entering them in Studio.

Open **Administration → Authentication & Providers** to configure the registry. Provider names, enabled state, OAuth client IDs, write-only client secrets, callback URLs, scopes, endpoint URLs, and publishing policies are saved in the database. Changes apply on the next request. **Add OAuth2** and **Add OIDC** register custom sign-in providers. For OIDC, enter the issuer and JWKS URL. For OAuth2, enter a user info endpoint and its stable subject claim. Provider endpoints use public HTTPS, and each callback must match the displayed Studio origin and provider route.

Use **Feature flags** to control sign-in, new account connections, direct publishing, scheduling, and analytics updates. In local mode, configure a provider, open **Settings → Sign in with SSO** and sign in once, then sign out. The local **Settings → User roles** panel can appoint the first SSO Admin. Sign back in as that Admin before enabling **Require sign-in**. Existing articles stay in the local workspace. Production requires SSO from startup.

Keep `STUDIO_PROVIDER_KEY` in the server secret store, or let the API use the existing `STUDIO_PUBLISHING_KEY`. Both values are Fernet keys. Give the API and workers the same keys. Stored client secrets are write-only in Administration. Rotating an OAuth client secret in Administration takes effect without restarting. Changing a connection’s trust endpoints or client ID can require reauthorization.

Set `STUDIO_SSO_ORIGIN` to the exact external HTTPS origin. Use the same randomly generated `STUDIO_API_KEY` on the backend and frontend. For a fresh production deployment, the backend settings below can bootstrap the first identity provider. Administration settings take precedence once saved. The callback URL is on the frontend.

| Provider | Backend settings | Callback path |
| --- | --- | --- |
| Microsoft Entra ID | `STUDIO_SSO_ENTRA_TENANT_ID`, `STUDIO_SSO_ENTRA_CLIENT_ID`, `STUDIO_SSO_ENTRA_CLIENT_SECRET` | `/api/studio/auth/entra/callback` |
| Google | `STUDIO_SSO_GOOGLE_CLIENT_ID`, `STUDIO_SSO_GOOGLE_CLIENT_SECRET` | `/api/studio/auth/google/callback` |
| GitHub | `STUDIO_SSO_GITHUB_CLIENT_ID`, `STUDIO_SSO_GITHUB_CLIENT_SECRET` | `/api/studio/auth/github/callback` |

Register a web application for each provider you enable. Entra sign-in is restricted to the configured directory. Entra and Google use OpenID Connect. GitHub uses its OAuth App web flow. Each new user starts as a Reader.

To bootstrap the first administrator, sign in and copy the **Workspace ID** from **Settings → Your account**. From the backend environment, run `python -m studio_auth --user-id WORKSPACE_ID --role Admin`. Use the Studio backend's Python virtual environment in local development. The administrator can then assign roles under **Settings → User roles**. Updated permissions apply on the next request.

| Role | Permissions within the user’s workspace |
| --- | --- |
| Reader | Read articles, assets, publication history, and analytics. |
| Author | Reader permissions plus article generation and publication drafts. |
| Editor | Author permissions plus editorial approval and change requests. |
| Publisher | Editor permissions plus account connections, publishing, scheduling, and analytics updates. |
| Admin | Publisher permissions plus user role management. |

Each provider identity owns a separate workspace. Existing single-user data stays in the local workspace. Media intentionally released for an approved external publication remains accessible to that destination.

## Editorial workflow

New articles default to **Technical Storytelling**. Choose an audience, writing style, and teaching preferences in **New article**, or save workspace defaults under **Settings → Author preferences**. Use **Article Studio** to edit Markdown and **Article Library** to clone, archive, restore, or move articles to the Recycle Bin.

The article reader highlights fenced code blocks and provides code-only copy, download, optional line numbers, and expand/collapse controls. Add a filename to a fenced block with metadata such as `filename=src/main.py` to include it in a lab project download. Code is highlighted when the language is recognized.

The **Indian Technical Storytelling Engine** guides new drafts and reviews edited articles. It uses original scenarios grounded in Indian work or everyday life, with short paragraphs, bold insights, worked examples, and takeaways. In **Article Studio → Editorial review**, expand **Indian storytelling findings** to see what needs revision. A failing review keeps the draft editable and blocks approval, scheduling, and publishing. After a revision, select **Run quality check** to review it again.

Article Studio formats section summaries, examples, and key insights as portable Markdown callouts and places a branded hero, supporting visuals, an architecture diagram, and a closing graphic along the article. Every generated article passes through **Humanization** before editorial review and delivery. The **Reader experience review** includes humanization, beginner friendliness, and overall experience scores.

Select **Improve Article** to choose targeted changes, including storytelling, humor, structure, and visual flow. The preview shows the current step, progress, and an estimated time remaining once model work has been measured. Compare the proposed quality scores with the previous review when scores are available. Use **Apply revision** after reviewing the preview.

**Improve Article 2.0** defaults to **Complete improve**. Choose **Quick** for readability and formatting, **Deep** for explanations and examples, **Visual** for diagrams and image consistency, or **Practical** for missing implementation labs. The engine records section findings and an improvement plan, then reuses Copilot, Architecture Diagram Studio, and the existing visual and lab services. Useful sections and visuals are retained when no relevant weakness is found.

Review original and revised sections side by side, including rendered diagrams and images, measured Markdown changes, and a text diff. **Accept all changes**, **Accept selected changes**, **Reject changes**, and **Regenerate this change** operate on the current preview. Heading changes that affect navigation and new lab sections are grouped into an atomic article change. Applying creates a version and clears editorial approval; Version history can restore the earlier article and its retained assets.

Unchanged output is reported as **NO_CHANGES**, and failed actions are listed explicitly. Partial previews retain successful changes. **Resume unfinished work** reuses completed section checkpoints. After a local worker restart, interrupted previews become resumable. If saving succeeds but refreshing the reader fails, **Reload saved article** retries the refresh without applying the revision twice.

Administration includes **Article Improvement** settings for the default mode, diagrams, formats, images, practical examples, humanization, action attempt limits, and evaluated quality thresholds. Actual change verification and preview acceptance are always required. See [the implementation and verification report](docs/article-improvement-verification.md) for the investigation, validation coverage, and limitations.

In **Article Studio → Article Copilot**, choose the whole article, a section, or a paragraph and enter an editing instruction. Copilot previews edits after checking protected Markdown, citations, and technical claims. Applying a preview creates a version and makes the applied request available to later Copilot requests. **Version history** shows saved text and line-by-line comparisons. Restoring an earlier version, including through **Roll back last change**, creates a new current version.

Use **Article outline** to expand or collapse sections and reorder them by dragging or using **Move up** and **Move down**. Copilot can also restructure Markdown from natural-language requests, generate branded visual assets, and prepare a LinkedIn draft. **Version history → Audit history** shows recorded article and publishing events.

To create a lab, open **Article Copilot**, select the whole article, and choose **Generate Practical Lab**. Review the proposed article changes, then apply them. The **Download Complete Lab** link appears when the saved article contains named code files. The ZIP is built from those exact fenced code blocks. Python and JSON get syntax checks. Generated code is not executed and is labelled **NOT EXECUTION-VERIFIED**, so inspect the project before running it.

Scheduling and delivery require humanization and an **Overall Experience Score of 90 or higher for the current revision**. Applying an edit or restoring a version clears its publishing review. Run **Run quality check** in Article Studio to assess the updated draft.

Enable **World Class Content Mode** in Administration or on a new article to require a passing quality check, a rendered diagram, and editorial approval before delivery. Editing an article clears its previous approval. **Analytics Center** shows Studio reading activity alongside engagement reported by publishing destinations.

Open **Idea Center** for daily rankings, source-based opportunities, the technology radar, bookmarks, and idea performance. **AI suggested topics** discovers current signals from the configured sources. **Hybrid discovery** ranks ideas around your query. **Use my own topic** opens the existing article form. Starting an article from an idea preserves its identity for engagement reporting.

**Idea Center > Thought Leadership** analyzes existing ideas using trend evidence and collected editorial research. If Qdrant is configured, it also searches the workspace knowledge index and indexes the resulting opportunities under the `thought_leadership` collection prefix. Choose a focus topic or inspect the leading ideas, overlooked problems, counterarguments, architecture shifts, radar, and 3-, 6-, 12-, and 24-month scenarios. Forecast confidence is a heuristic evidence score, not a calibrated probability. A gap is unknown if there is no comparable editorial sample. **Generate article** hands the topic and allowed source URLs to the existing editorial workflow. Recorded publication metrics feed back into later scoring.

Public feeds, GitHub release feeds and repository search, Dev.to, and Stack Overflow work without a search key. `BRAVE_SEARCH_API_KEY` enables indexed discovery across the other configured sources, including publicly indexed LinkedIn pages. `STUDIO_IDEATION_MODEL` optionally requests model-assisted educational angles from a local Ollama model. The agent still ranks ideas from source evidence when the model is unavailable. Trend and LinkedIn scores are estimates. An editorial gap refers to the sampled articles, and unavailable sources appear in the discovery report. Daily rankings refresh on the first Idea Center visit of the UTC day in local mode and through Celery Beat in production.

- Choose a domain, profile, output length, and channels. Custom profiles accept a text or Markdown sample. Inferred profiles appear in Style Library and can be reused on later runs. Their embeddings are indexed when Qdrant is enabled.
- Track background generation in **Article Studio**. The progress panel shows the current phase and section, saved checkpoints, and an estimated time remaining after writing begins. If a run pauses, choose **Resume generation** to continue from the last saved paragraph or phase.
- Runs support up to 12,000 words. Longer drafts use subsections and paragraph groups. Each section is reviewed independently. The per-request token budget defaults to 1,000 and can be configured with STUDIO_ARTICLE_OUTPUT_BUDGET.
- Attach up to four reference files per article, up to 5 MB each. Supported formats are text-based PDF, DOCX, XLSX, Markdown, TXT, CSV, TSV, and JSON. Uploads can be combined with URLs or used alone. The studio saves extracted text with that article run and lists it in the source map. Large documents are excerpted, Excel formulas are read from saved values, and scanned PDFs require OCR before uploading.
- Search the Knowledge Base by keyword. Choose a domain to use Qdrant hybrid search when configured. Research Center uses the configured search provider for recent results and otherwise shows a curated domain reference.
- Review evidence, flagged claims, citation coverage, SEO metadata, and channel copy. Quality scores are model estimates. Review citations before publication.
- Open **Publishing Hub** and select a completed article. Prepare editable copy for each platform, save a draft, schedule it, or approve immediate delivery. **Repurpose for multiple platforms** creates local drafts in one step. Review and edit them from the publishing queue. The studio uses generated channel copy where available and derives platform-specific copy from the article otherwise.
- New drafts automatically receive a hero and five platform graphics. The writer places supporting and architecture illustrations according to the article length and section headings. Thought Leadership runs add trend, scenario, radar, shift, and summary graphics. Select **LinkedIn Carousel** or choose an article over 5,000 words to create a seven-slide carousel. **Visual assets** and **LinkedIn Studio** provide SVG and PNG downloads. Visuals are rendered locally from the article outline and synthesized concepts.
- Set `STUDIO_BRAND_THEME` to `dark` or `light`, `STUDIO_BRAND_PRIMARY` and `STUDIO_BRAND_SECONDARY` to hex colors, `STUDIO_BRAND_TYPOGRAPHY` to `sans`, `serif`, or `mono`, and `STUDIO_BRAND_STYLE` to `editorial`, `blueprint`, or `minimal` in the worker environment. With Qdrant configured, use the **Visual library** in Article Studio to find related workspace assets.
- Read rendered diagrams in the article. SVG is preferred and PNG is available as a fallback. Use the diagram controls to zoom, open fullscreen, or download either format. Unsupported or failed diagrams show “Diagram temporarily unavailable.” Raw source is private and only accessible through **View Source** after entering a separate `STUDIO_DIAGRAM_EDITOR_KEY` (at least 16 characters).
- Export Markdown or save a platform draft. Embedded Markdown images reference the studio when exported. LinkedIn, WordPress, and legacy Medium publishing upload rendered PNG files. Dev.to, Hashnode, and Ghost use approved PNGs at the studio’s public HTTPS origin. Set `STUDIO_PUBLIC_MEDIA_BASE_URL` on the backend and publisher worker. External publication requires explicit approval. Local schedules run while the API is open. Production schedules use Celery Beat.
- Configure each publishing account through server-side environment variables. LinkedIn posts attach the generated LinkedIn image when present. LinkedIn articles and carousels are exportable. WordPress uses the generated featured image and uploads inline media. Medium direct delivery needs a working legacy integration token. Dev.to and Hashnode use approved PNGs at the studio's public HTTPS origin, configured with `STUDIO_PUBLIC_MEDIA_BASE_URL` or `STUDIO_PUBLIC_DIAGRAM_BASE_URL`.
- Record metrics from published posts in Analytics Center. The outline agent can use previously observed headlines, hooks, profiles, and publishing times as editorial input. Engagement is stored with the publication and indexed in Qdrant when enabled.

## Publishing account setup

Keep one Fernet key in the API and all publishing workers. Treat the key as a secret and keep it separate from the database. In local development, an ignored file can supply it across restarts. Run these commands from the repository root before starting the backend in the same shell.

```powershell
if (-not (Test-Path .studio-publishing-key)) {
    .\studio-api\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" |
        Set-Content .studio-publishing-key -Encoding ascii
}
$env:STUDIO_PUBLISHING_KEY = (Get-Content .studio-publishing-key -Raw).Trim()
```

| Platform | Connection in the Hub |
| --- | --- |
| LinkedIn | OAuth with Sign In with LinkedIn using OpenID Connect and Share on LinkedIn. Set the OAuth client ID, secret, and LinkedIn API version. LinkedIn issues refresh tokens only for eligible apps. |
| X | OAuth 2.0 with PKCE and write access. Set the OAuth client ID and secret. |
| Facebook Pages | Facebook Login with Page permissions and the Page ID. Set the OAuth client ID, secret, and Graph API version. |
| Threads | Threads OAuth. Set the OAuth client ID and secret and grant publishing and insights permissions. |
| Dev.to, Hashnode | A Dev.to API key or a Hashnode personal access token and publication ID. |
| WordPress | WordPress.com OAuth, or a self-hosted WordPress application password. Configure the OAuth app in Administration. |
| Ghost | A Ghost Admin API key. For Ghost and self-hosted WordPress, add approved site hostnames to `STUDIO_PUBLISHING_SITE_HOSTS`. |
| Bluesky | A Bluesky-hosted account and app password. |
| Medium | Existing legacy OAuth client credentials or an existing integration token. Medium does not onboard new API integrations. |
| Substack | Markdown export for the Substack editor. |

For publishing OAuth, set `STUDIO_PUBLISHING_ORIGIN` to the origin the browser uses. Register the exact callback `<origin>/api/studio/connections/<platform>/callback`, with the slug `linkedin`, `wordpress`, `x`, `facebook`, or `threads`. Use HTTPS in production. Provider permissions still apply. SSO uses per-user connections. Environment-based publishing credentials remain available in local single-user mode.

On the **Analytics** tab, sync available metrics for Dev.to, X, Facebook Pages, Threads, and Bluesky. Enter dashboard metrics manually on the other platforms. The studio calculates CTR when impressions and click-throughs are available. Recorded performance feeds the existing ideation, thought leadership, and editorial learning workflows.

## Verification

### Automatic article diagrams

New article runs default to **Diagram generation: Automatic**. Section planning selects Mermaid for RAG, agent, process, and sequence workflows, and Draw.io for Azure and deployment architecture. Choose Mermaid, Draw.io, or Disabled to override the run preference. Administration exposes **Article Generation / Diagram Settings**, including enabled formats, brand styling, validation, retries, editing, and required-diagram publishing policy. Settings are saved with each run.

The section workflow reuses Architecture Diagram Studio's source formats and renderer: it creates editable source, validates the supported syntax and component labels, saves SVG and PNG assets, and inserts image references at the end of the planned sections before editorial review. These technical diagrams are separate from template-generated article graphics. Reader responses do not expose raw diagram source.

After retries, an unavailable diagram is recorded as failed while article text remains available. Approval and publication enforce the run's diagram policy. Copilot can regenerate diagrams, convert formats, add sequence diagrams, improve layout, and apply consistent styling; applying a preview uses the existing article version history.

See [automatic-diagram verification](docs/automatic-diagram-verification.md) for test results, saved sample assets, and remaining verification limits.

Run `.\.venv\Scripts\python.exe -m pytest` in `studio-api` and `npm.cmd run build` in `studio`. The API tests cover extraction, tenant filtering, the editorial workflow, publication approval, duplicate protection, and engagement recording with controlled external services.

The CI workflow also runs service tests against PostgreSQL, Redis, and Qdrant. For a local service test run, set `STUDIO_TEST_DATABASE_URL`, `STUDIO_TEST_REDIS_URL`, or `STUDIO_TEST_QDRANT_URL` to disposable test services. The tests add fixture data.

Data files from the former generator are outside the studio runtime and can be migrated explicitly.
