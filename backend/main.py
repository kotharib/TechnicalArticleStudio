import os
import json
import re
import base64
import time
import requests
from typing import Optional, Union, List, Dict
from fastapi import FastAPI, HTTPException, Response, File, UploadFile, Form, Query
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from langchain.chains import LLMChain
from langchain_openai import ChatOpenAI
from langchain.schema import SystemMessage, HumanMessage
from langchain.prompts.chat import ChatPromptTemplate
from langchain.output_parsers import StructuredOutputParser, ResponseSchema
from schemas import ArticleRequest, ArticleResponse, IngestRequest, LinkedInPostRequest, EthicsReport, EvaluationReport, SourceDocument
from article_store import save_article, get_all_articles, initialize_store, delete_articles
from retrieval import add_documents_to_store, build_retrieval_context
import openai
from file_processor import extract_text_from_file

load_dotenv()

app = FastAPI(title="AI Article Generator Agent")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

initialize_store()

AI_PROVIDER = os.getenv("AI_PROVIDER", "openai").lower()
AI_MODEL = os.getenv("AI_MODEL", "gpt-4o-mini")
AI_IMAGE_MODEL = os.getenv("AI_IMAGE_MODEL", "dall-e-3")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    raise RuntimeError("OPENAI_API_KEY is required in environment")

OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "").strip()
if OPENAI_BASE_URL:
    os.environ["OPENAI_API_BASE"] = OPENAI_BASE_URL

llm = ChatOpenAI(temperature=0.7, model_name=AI_MODEL, cache=False)

# Initialize OpenAI client for image generation
openai_client = openai.OpenAI(api_key=OPENAI_API_KEY)
if OPENAI_BASE_URL:
    openai_client.base_url = OPENAI_BASE_URL

LINKEDIN_CLIENT_ID = os.getenv("LINKEDIN_CLIENT_ID")
LINKEDIN_CLIENT_SECRET = os.getenv("LINKEDIN_CLIENT_SECRET")
LINKEDIN_REDIRECT_URI = os.getenv("LINKEDIN_REDIRECT_URI", "http://127.0.0.1:8000/linkedin/callback")
LINKEDIN_AUTHOR_URN = os.getenv("LINKEDIN_AUTHOR_URN")
LINKEDIN_ORGANIZATION_URN = os.getenv("LINKEDIN_ORGANIZATION_URN")

linkedin_token_cache = {
    "access_token": None,
    "expires_at": 0,
}


def _get_linkedin_env_access_token() -> Optional[str]:
    return os.getenv("LINKEDIN_ACCESS_TOKEN")


def _get_cached_linkedin_token() -> Optional[str]:
    token = linkedin_token_cache.get("access_token")
    expires_at = linkedin_token_cache.get("expires_at", 0)
    if token and expires_at and expires_at > int(time.time()):
        return token
    return None


def get_linkedin_access_token() -> str:
    access_token = _get_linkedin_env_access_token()
    if access_token:
        return access_token

    access_token = _get_cached_linkedin_token()
    if access_token:
        return access_token

    raise HTTPException(
        status_code=400,
        detail=(
            "LinkedIn is not authorized. Configure LINKEDIN_ACCESS_TOKEN or authorize via client ID/secret. "
            "Visit /linkedin/auth-url to start authorization."
        ),
    )


def _fetch_linkedin_author_urn(access_token: str) -> str:
    if LINKEDIN_AUTHOR_URN:
        return LINKEDIN_AUTHOR_URN
    if LINKEDIN_ORGANIZATION_URN:
        return LINKEDIN_ORGANIZATION_URN

    response = requests.get(
        "https://api.linkedin.com/v2/me",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30,
    )
    if response.status_code != 200:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve LinkedIn author URN: {response.status_code} {response.text[:300]}",
        )

    data = response.json()
    if data.get("id"):
        return f"urn:li:person:{data['id']}"
    raise HTTPException(
        status_code=500,
        detail="LinkedIn returned no valid profile URN.",
    )


def get_linkedin_auth_url() -> str:
    if not LINKEDIN_CLIENT_ID or not LINKEDIN_CLIENT_SECRET:
        raise HTTPException(
            status_code=400,
            detail="LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET must be configured to authorize via OAuth.",
        )

    state = "article_generator_state"
    scope = "r_liteprofile w_member_social"
    return (
        "https://www.linkedin.com/oauth/v2/authorization"
        f"?response_type=code&client_id={LINKEDIN_CLIENT_ID}"
        f"&redirect_uri={requests.utils.requote_uri(LINKEDIN_REDIRECT_URI)}"
        f"&state={state}&scope={requests.utils.requote_uri(scope)}"
    )


def exchange_linkedin_code(code: str) -> dict:
    token_response = requests.post(
        "https://www.linkedin.com/oauth/v2/accessToken",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": LINKEDIN_REDIRECT_URI,
            "client_id": LINKEDIN_CLIENT_ID,
            "client_secret": LINKEDIN_CLIENT_SECRET,
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30,
    )
    if token_response.status_code != 200:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to exchange LinkedIn code for token: {token_response.status_code} {token_response.text[:300]}",
        )

    token_data = token_response.json()
    access_token = token_data.get("access_token")
    expires_in = token_data.get("expires_in", 0)
    if not access_token:
        raise HTTPException(
            status_code=500,
            detail="LinkedIn token exchange did not return an access token.",
        )

    expires_at = int(time.time()) + int(expires_in)
    linkedin_token_cache["access_token"] = access_token
    linkedin_token_cache["expires_at"] = expires_at
    return token_data


def post_to_linkedin_article(summary: str, hashtags: Union[str, list], title: Optional[str] = None, article: Optional[str] = None) -> dict:
    access_token = get_linkedin_access_token()
    author_urn = _fetch_linkedin_author_urn(access_token)

    post_text = _build_linkedin_post_body(summary, hashtags)

    payload = {
        "author": author_urn,
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": post_text},
                "shareMediaCategory": "NONE",
            }
        },
        "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
    }

    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }

    response = requests.post("https://api.linkedin.com/v2/ugcPosts", json=payload, headers=headers, timeout=30)
    if response.status_code not in (200, 201):
        raise HTTPException(
            status_code=500,
            detail=f"LinkedIn post failed with status {response.status_code}: {response.text[:300]}",
        )

    try:
        return response.json()
    except ValueError:
        return {"detail": "LinkedIn post succeeded, but response could not be parsed."}


def generate_images(image_descriptions: list) -> list:
    if not AI_IMAGE_MODEL or not AI_IMAGE_MODEL.strip():
        return []

    generated_images = []

    for i, description in enumerate(image_descriptions[:4]):  # Limit to 4 images
        try:
            enhanced_description = f"Professional technical diagram: {description}. Clean, modern design with clear labels, high contrast, suitable for technical documentation."

            response = openai_client.images.generate(
                model=AI_IMAGE_MODEL,
                prompt=enhanced_description,
                size="1024x1024",
                quality="standard",
                n=1,
            )

            image_record = response.data[0]

            if isinstance(image_record, dict):
                image_url = image_record.get('url') or image_record.get('b64_json')
                if image_url and image_record.get('b64_json'):
                    image_url = f"data:image/png;base64,{image_url}"
            else:
                image_url = getattr(image_record, 'url', None)
                if not image_url and getattr(image_record, 'b64_json', None):
                    image_url = f"data:image/png;base64,{image_record.b64_json}"

            if not image_url:
                raise ValueError("Image generation returned no usable image URL or base64 data.")

            generated_images.append({
                "url": image_url,
                "description": description,
                "alt": f"Technical illustration {i+1}: {description}"
            })

        except Exception as e:
            # If provider does not support image generation endpoint (404/Not Found), log gracefully and stop trying further images
            error_str = str(e)
            print(f"Image generation warning for image {i+1}: {error_str}")
            if "404" in error_str or "not_found" in error_str or "does not exist" in error_str:
                print("Provider does not support image generation endpoint (/v1/images/generations). Skipping remaining images.")
                break
            continue
    return generated_images



def generate_mermaid_diagrams(description: str, domain: str = "Architecture", max_diagrams: int = 2) -> list:
    """Generate domain-aware Mermaid architecture/workflow diagrams based on topic description and domain.
    Returns Mermaid diagram syntax wrapped in <div class="mermaid"> elements.
    """
    if not description:
        return []

    diagrams = []
    comp = description.strip()
    domain_lower = (domain or "").lower()

    if "sql" in domain_lower or "data" in domain_lower:
        flow_diagram = f"""<div class="mermaid">
graph TD
    A["Ingestion Source"] -->|Extract & Load| B["Raw Data Buffer"]
    B -->|Transform & Index| C["{comp} Storage Engine"]
    C -->|Query Optimizer| D["Analytical Views / Output"]
    
    style A fill:#4f46e5,color:#fff,stroke:#312e81,stroke-width:2px
    style B fill:#7c3aed,color:#fff,stroke:#4c1d95,stroke-width:2px
    style C fill:#0891b2,color:#fff,stroke:#164e63,stroke-width:2px
    style D fill:#059669,color:#fff,stroke:#064e3b,stroke-width:2px
</div>"""
    elif "ai" in domain_lower or "agent" in domain_lower:
        flow_diagram = f"""<div class="mermaid">
graph LR
    A["User Request / Trigger"] --> B["Agent Orchestrator"]
    B -->|Query Context| C["Vector Database / RAG"]
    C -->|Retrieved Chunks| B
    B -->|Reasoning Prompt| D["LLM Inference Core"]
    D -->|Tool Call / Action| E["Execution Engine ({comp})"]
    E -->|Structured Output| A
    
    style A fill:#4f46e5,color:#fff,stroke:#312e81,stroke-width:2px
    style B fill:#7c3aed,color:#fff,stroke:#4c1d95,stroke-width:2px
    style C fill:#0891b2,color:#fff,stroke:#164e63,stroke-width:2px
    style D fill:#d97706,color:#fff,stroke:#78350f,stroke-width:2px
    style E fill:#059669,color:#fff,stroke:#064e3b,stroke-width:2px
</div>"""
    elif "azure" in domain_lower or "cloud" in domain_lower:
        flow_diagram = f"""<div class="mermaid">
graph LR
    A["API Gateway / Frontdoor"] --> B["Cloud Compute Core"]
    B -->|Async Event| C["Event Grid / Service Bus"]
    C -->|Worker Process| D["{comp} Microservice"]
    D -->|Persist State| E["Azure Cosmos DB / Storage"]
    
    style A fill:#0284c7,color:#fff,stroke:#075985,stroke-width:2px
    style B fill:#4f46e5,color:#fff,stroke:#312e81,stroke-width:2px
    style C fill:#7c3aed,color:#fff,stroke:#4c1d95,stroke-width:2px
    style D fill:#0891b2,color:#fff,stroke:#164e63,stroke-width:2px
    style E fill:#059669,color:#fff,stroke:#064e3b,stroke-width:2px
</div>"""
    else:
        flow_diagram = f"""<div class="mermaid">
graph LR
    A["Client / Caller"] -->|Request| B["API Controller"]
    B -->|Execute Logic| C["{comp} Processing Module"]
    C -->|State & I/O| D["Data Repository / Store"]
    D -->|Result| C
    C -->|Response Payload| B
    B -->|HTTP Output| A
    
    style A fill:#4f46e5,color:#fff,stroke:#312e81,stroke-width:2px
    style B fill:#7c3aed,color:#fff,stroke:#4c1d95,stroke-width:2px
    style C fill:#0891b2,color:#fff,stroke:#164e63,stroke-width:2px
    style D fill:#059669,color:#fff,stroke:#064e3b,stroke-width:2px
</div>"""

    diagrams.append(flow_diagram)
    return diagrams[:max_diagrams]


ARTICLE_SCHEMA = [
    ResponseSchema(name="article", description="The full article body with HTML formatting, images, and engaging content"),
    ResponseSchema(name="images", description="List of image descriptions for DALL-E generation"),
    ResponseSchema(name="linkedin_summary", description="Optimised LinkedIn summary less than 3000 characters"),
    ResponseSchema(name="hashtags", description="Professional hashtags suitable for the description topic"),
    ResponseSchema(name="ethics_observations", description="Responsible AI and ethics review summary"),
]

parser = StructuredOutputParser.from_response_schemas(ARTICLE_SCHEMA)
FORMAT_INSTRUCTIONS = parser.get_format_instructions()

PROMPT_TEMPLATE = """
You MUST write a highly professional, publication-grade technical article exclusively about: {description}

Domain / Tech Stack: {domain}
Mode: {mode}
Target Platform: {platform}
Target Audience: {audience}
Writing Style: {style}
Include Code Examples: {include_code_examples}

{context_section}

CRITICAL REQUIREMENTS & PUBLICATION STANDARDS:
1. Topic Focus: Stay 100% focused on "{description}". Do NOT diverge to generic tech summaries or unrequested topics.
2. Tone & Persona: Write as a Principal Software Architect or Staff Engineer publishing an authoritative engineering post (like AWS Architecture Blog, Uber Engineering, or Netflix Tech Blog). Voice must be authoritative, practical, precise, and highly authentic.
3. STRICTLY BANNED AI BUZZWORDS & CLICHÉS:
   - NEVER use phrases like: "in today's digital landscape", "in the rapidly evolving world", "delve into", "game-changer", "testament to", "tapestry", "beacon of", "let's explore", "it is worth noting", "moreover, it is important to remember", "holistic approach", "seamlessly".
   - Present engineering facts, concrete latency/throughput trade-offs, architecture decisions, and code directly without conversational padding or promotional fluff.
4. Audience & Platform Adaptation:
   - Platform ({platform}): Format headers, callout boxes, code blocks, and visual hierarchy specifically for {platform} standards.
   - Audience ({audience}): Match depth strictly to {audience}. For Developers/Architects, provide exact config parameters, memory/CPU trade-offs, and robust production-ready code. For Executives, emphasize business ROI, operational velocity, security posture, and SLA impacts.
5. Code Examples ({include_code_examples}):
   - If Include Code Examples is Yes: Provide complete, runnable, production-ready code blocks in the primary language for {domain} (e.g., Python, C#, T-SQL, TypeScript, Azure SDK). 
     - MUST include explicit type hints/annotations.
     - MUST include defensive error handling (`try/except` or `try/catch`) and logging.
     - MUST use realistic config names, avoid hardcoded secrets, and include brief inline code comments. Wrap code in `<pre><code class="language-...">`.
   - If Include Code Examples is No: Provide concrete step-by-step logic algorithms, configuration tables, parameters, and operational schemas.
6. Grounding & Citations:
   - If Grounding Reference Context is provided above, ground your technical facts using that context and insert inline citations like `[1]`, `[2]` linking to reference sources. Always add a "References & Further Reading" section at the end if citations are used.
7. Topic-Specific Custom Mermaid Architecture Diagram:
   - MUST include at least ONE valid, custom Mermaid diagram enclosed inside `<div class="mermaid">` inside the Architecture / Workflow section.
   - Syntax format example:
     <div class="mermaid">
     graph TD
         A["Component A ({description})"] --> B["Component B"]
         ...
     </div>
   - Use custom, exact component names related directly to "{description}" (e.g., specific microservice names, message queues, caches, databases, or API routes). Do NOT use generic placeholders like "Client -> Server -> DB".
8. Structured HTML & Visual Callout Boxes:
   - Enclose key takeaways and executive summaries in visual callout boxes:
     - Executive Summary: `<div class="callout executive"><h3>Executive Summary</h3><p>...</p></div>`
     - Tips/Best Practices: `<div class="callout tip"><strong>Pro-Tip:</strong> ...</div>`
     - Warnings/Pitfalls: `<div class="callout warning"><strong>Production Pitfall:</strong> ...</div>`
     - Technical Notes: `<div class="callout info"><strong>Architectural Note:</strong> ...</div>`

MANDATORY SECTIONS (All focused strictly on {description}):
1. Title - Authoritative, engaging technical headline referencing {description}
2. Executive Summary Callout Box (`<div class="callout executive">...</div>`)
3. Problem Statement & Engineering Motivation - Pain points, scale issues, or limitations solved by {description}
4. System Architecture & Workflow - Detailed breakdown with a topic-specific custom Mermaid diagram (`<div class="mermaid">...</div>`)
5. Practical Implementation Guide - Step-by-step production setup (with full code snippets if requested)
6. Performance, Benchmarks & Real-World Trade-Offs - Latency overhead, memory footprint, edge cases, and failure modes
7. Production Security & Resilience Considerations - Auth, encryption, retry strategies, and rate-limiting
8. Key Takeaways - Actionable bullet points summarizing core conclusions
9. References & Further Reading (if grounding context was used)

JSON OUTPUT FORMAT:
Return ONLY valid JSON matching this exact structure:
{{
  "article": "<complete HTML article with all sections and callout boxes>",
  "images": [
    "Detailed technical architecture diagram prompt 1 for {description}",
    "Detailed technical architecture diagram prompt 2 for {description}"
  ],
  "linkedin_summary": "Crisp, post-ready summary tailored for professional sharing",
  "hashtags": ["#Hashtag1", "#Hashtag2", "#Hashtag3"]
}}
"""
PROMPT_TEMPLATE += "\nReturn only valid JSON. Do not include any extra text outside the JSON object.\n"



def serialize_article_object(article_obj):
    sections = []
    for key, value in article_obj.items():
        heading = key.replace("_", " ").title()
        if isinstance(value, dict):
            sub_sections = [f"### {sub_key.replace('_', ' ').title()}\n{sub_value}" for sub_key, sub_value in value.items()]
            sections.append(f"## {heading}\n" + "\n\n".join(sub_sections))
        elif isinstance(value, list):
            list_text = "\n".join([f"- {item}" for item in value])
            sections.append(f"## {heading}\n{list_text}")
        else:
            sections.append(f"## {heading}\n{value}")
    return "\n\n".join(sections)


FIELD_ALIAS_MAP = {
    "linkedin_summary": [
        "linkedin_summary",
        "linkedin_optimised_summary",
        "linkedin_optimized_summary",
        "linkedinSummary",
        "linkedin_optimised_summary",
    ],
    "hashtags": [
        "hashtags",
        "professional_hashtags",
        "professional_hashtag",
        "hash_tags",
        "tags",
    ],
    "ethics_observations": [
        "ethics_observations",
        "ethics_review",
        "ethics_observations_summary",
        "ethics_summary",
    ],
}


def normalize_parsed_output(parsed: dict) -> dict:
    if not isinstance(parsed, dict):
        return parsed

    # Normalize top-level alternative keys.
    for canonical, aliases in FIELD_ALIAS_MAP.items():
        if canonical not in parsed:
            for alias in aliases:
                if alias in parsed:
                    parsed[canonical] = parsed.pop(alias)
                    break

    if isinstance(parsed.get("article"), dict):
        article_obj = parsed["article"]

        for canonical, aliases in FIELD_ALIAS_MAP.items():
            if canonical not in parsed:
                for alias in aliases:
                    if alias in article_obj:
                        parsed[canonical] = article_obj.pop(alias)
                        break

        parsed["article"] = serialize_article_object(article_obj)

    if isinstance(parsed.get("article"), list):
        parsed["article"] = "\n\n".join([str(item) for item in parsed["article"]])

    # Normalize image descriptions into a simple list of strings.
    images = parsed.get("images")
    if isinstance(images, str):
        # Convert a comma-separated string or newline-separated list into an array
        images = [item.strip() for item in re.split(r"[\n,]+", images) if item.strip()]
        parsed["images"] = images
    elif isinstance(images, list):
        normalized_images = []
        for item in images:
            if isinstance(item, str):
                normalized_images.append(item)
            elif isinstance(item, dict):
                # prefer description fields
                normalized_images.append(
                    item.get("description") or item.get("alt") or item.get("caption") or json.dumps(item)
                )
            else:
                normalized_images.append(str(item))
        parsed["images"] = [img for img in normalized_images if img]

    return parsed


def validate_topic_presence(article_text: str, description: str) -> bool:
    """Validate that the article stays on the requested topic with lenient checking."""
    if not article_text or not description:
        return False

    # Clean and normalize text
    article_lower = article_text.lower()
    description_lower = description.lower().strip()

    # Remove HTML tags for checking
    import re
    article_lower = re.sub(r'<[^>]+>', '', article_lower)

    # Exact phrase match is preferred
    if description_lower in article_lower:
        return True

    # For short descriptions (like "Azure Functions"), be very lenient
    if len(description.split()) <= 3:
        # Check if all words from description appear in article
        desc_words = set(description_lower.split())
        article_words = set(article_lower.split())
        if desc_words.issubset(article_words):
            return True

    # Fall back to token coverage for multi-word descriptions
    tokens = [token for token in re.findall(r"\w+", description_lower) if len(token) > 2]
    if not tokens:
        return description_lower in article_lower

    # Be very lenient - require at least 50% of tokens for longer descriptions, minimum 1
    matched = sum(1 for token in tokens if token in article_lower)
    min_required = max(1, len(tokens) // 2)
    return matched >= min_required


def extract_json_object(raw_text: str) -> dict:
    """Extract JSON object from LLM response with robust error handling."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Model returned empty output")

    text = raw_text.strip()
    print(f"DEBUG: Extracting JSON from: {text[:300]}...")

    # Try direct JSON parsing first
    try:
        if text.startswith("{") and text.endswith("}"):
            return json.loads(text)
    except json.JSONDecodeError as e:
        print(f"DEBUG: Direct JSON parse failed: {e}")

    # Try to extract JSON from markdown code blocks
    import re
    json_pattern = r'```(?:json)?\s*(\{.*?\})\s*```'
    match = re.search(json_pattern, text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError as e:
            print(f"DEBUG: Markdown JSON parse failed: {e}")

    # Try to find JSON object boundaries with better error handling
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"No JSON object found in model output. Raw output starts with: {text[:200]}...")

    candidate = text[start:end+1]
    print(f"DEBUG: JSON candidate: {candidate[:300]}...")

    try:
        return json.loads(candidate)
    except json.JSONDecodeError as e:
        print(f"DEBUG: JSON parse error: {e}")
        # Try to fix common issues
        candidate = candidate.replace('\\"', '"').replace("\\'", "'")
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            raise ValueError(f"Failed to parse JSON after cleanup: {str(e)}. Candidate: {candidate[:300]}...")


article_prompt = ChatPromptTemplate.from_messages([
    SystemMessage(content="You are a senior technical writer who enforces responsible AI guidelines. You MUST write about the exact requested topic and never drift to another subject. If the user asks for a specific topic, do not substitute or broaden it. Stay focused on the exact topic provided."),
    HumanMessage(content=PROMPT_TEMPLATE),
])


def build_article_chain():
    return LLMChain(llm=llm, prompt=article_prompt)


@app.post("/ingest")
async def ingest_document(request: IngestRequest):
    try:
        add_documents_to_store([
            {
                "source": request.source,
                "domain": request.domain,
                "text": request.content,
            }
        ])
        result = save_article(request.source, request.domain, request.content)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/ingest/file")
async def ingest_file(
    files: List[UploadFile] = File(...),
    source: str = Form(...),
    domain: str = Form(...),
    reference_link: str = Form(None),
):
    try:
        results = []
        for file in files:
            filename = file.filename or "upload.txt"
            try:
                content = extract_text_from_file(file.file, filename)
            except ValueError as ve:
                results.append({"filename": filename, "status": "failed", "error": str(ve)})
                continue

            add_documents_to_store([
                {
                    "source": source,
                    "domain": domain,
                    "text": content,
                }
            ])
            result = save_article(source, domain, content, reference_link)
            result["filename"] = filename
            results.append(result)

        return {
            "status": "completed",
            "total_files": len(files),
            "results": results,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/documents/{doc_id}")
async def delete_document(doc_id: int):
    try:
        documents = get_all_articles()
        doc_ids = [doc["id"] for doc in documents]
        if doc_id not in doc_ids:
            raise HTTPException(status_code=404, detail=f"Document with id {doc_id} not found")

        count = delete_articles([doc_id])
        return {"status": "deleted", "id": doc_id, "deleted_count": count}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/documents")
async def delete_documents(ids: str = Query(...)):
    try:
        id_list = [int(x.strip()) for x in ids.split(",") if x.strip()]
        if not id_list:
            raise HTTPException(status_code=400, detail="No valid IDs provided")

        documents = get_all_articles()
        existing_ids = {doc["id"] for doc in documents}
        invalid = [id_ for id_ in id_list if id_ not in existing_ids]
        if invalid:
            raise HTTPException(
                status_code=404,
                detail=f"Documents not found: {invalid}",
            )

        count = delete_articles(id_list)
        return {"status": "deleted", "ids": id_list, "deleted_count": count}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/documents")
async def list_documents():
    documents = get_all_articles()
    return {"documents": documents}

@app.get("/")
async def root():
    return {
        "status": "Article Generator API is running",
        "version": "1.0",
        "endpoints": ["/generate", "/ingest", "/documents"]
    }

@app.get("/favicon.ico")
async def favicon():
    return Response(status_code=204)


def _build_linkedin_post_body(summary: str, hashtags: Union[str, list]) -> str:
    hashtag_text = ""
    if hashtags:
        if isinstance(hashtags, str):
            hashtag_items = [tag.strip() for tag in re.split(r"[,\n ]+", hashtags) if tag.strip()]
        else:
            hashtag_items = [str(tag).strip() for tag in hashtags if str(tag).strip()]
        formatted_tags = [tag if tag.startswith("#") else f"#{tag}" for tag in hashtag_items]
        hashtag_text = " ".join(formatted_tags[:10])

    post_text = summary.strip()
    if hashtag_text:
        post_text = f"{post_text}\n\n{hashtag_text}"

    return post_text[:3000]


def post_to_linkedin_article(summary: str, hashtags: Union[str, list], title: Optional[str] = None, article: Optional[str] = None) -> dict:
    access_token = os.getenv("LINKEDIN_ACCESS_TOKEN")
    author_urn = os.getenv("LINKEDIN_AUTHOR_URN") or os.getenv("LINKEDIN_ORGANIZATION_URN")

    if not access_token or not author_urn:
        raise HTTPException(
            status_code=400,
            detail=(
                "LinkedIn integration is not configured. "
                "Please set LINKEDIN_ACCESS_TOKEN and LINKEDIN_AUTHOR_URN (or LINKEDIN_ORGANIZATION_URN) in the backend environment."
            ),
        )

    post_text = _build_linkedin_post_body(summary, hashtags)
    if not post_text:
        raise HTTPException(status_code=400, detail="LinkedIn post content is empty.")

    payload = {
        "author": author_urn,
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": post_text},
                "shareMediaCategory": "NONE",
            }
        },
        "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
    }

    headers = {
        "Authorization": f"Bearer {access_token}",
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }

    response = requests.post("https://api.linkedin.com/v2/ugcPosts", json=payload, headers=headers, timeout=30)
    if response.status_code not in (200, 201):
        raise HTTPException(
            status_code=500,
            detail=f"LinkedIn post failed with status {response.status_code}: {response.text[:300]}",
        )

    try:
        return response.json()
    except ValueError:
        return {"detail": "LinkedIn post succeeded, but response could not be parsed."}


def evaluate_article(article_text: str, mode: str) -> EvaluationReport:
    evaluator_prompt = ChatPromptTemplate.from_messages([
        SystemMessage(content="You are an evaluation assistant scoring an article. You MUST return only a valid JSON object."),
        HumanMessage(content="""
Evaluate the following article for:
- Technical Accuracy
- Clarity & Structure
- Creative Effectiveness
- Professional Tone
- Ethical Compliance

Article:
{article}

Return ONLY valid JSON with exactly the following keys:
technical_accuracy (integer from 0 to 5),
clarity_structure (integer from 0 to 5),
creative_effectiveness (integer from 0 to 5),
professional_tone (integer from 0 to 5),
ethical_compliance (integer from 0 to 5),
revision_needed (boolean),
revision_instructions (string or null)

Do not include any other text or markdown code blocks (e.g. ```json).
"""),
    ])
    evaluator_chain = LLMChain(llm=llm, prompt=evaluator_prompt)
    result = evaluator_chain.run(article=article_text)
    try:
        data = extract_json_object(result)
        return EvaluationReport(
            technical_accuracy=int(data.get("technical_accuracy", 4)),
            clarity_structure=int(data.get("clarity_structure", 4)),
            creative_effectiveness=int(data.get("creative_effectiveness", 4)),
            professional_tone=int(data.get("professional_tone", 4)),
            ethical_compliance=int(data.get("ethical_compliance", 4)),
            revision_needed=bool(data.get("revision_needed", False)),
            revision_instructions=data.get("revision_instructions")
        )
    except Exception as e:
        print(f"Error parsing evaluation report: {e}. Raw: {result}")
        return EvaluationReport(
            technical_accuracy=4,
            clarity_structure=4,
            creative_effectiveness=4,
            professional_tone=4,
            ethical_compliance=5,
            revision_needed=False,
            revision_instructions=f"Failed to parse evaluation report: {str(e)}"
        )


def generate_article_metadata(article_text: str, need_summary: bool, need_hashtags: bool) -> dict:
    metadata_items = []
    if need_summary:
        metadata_items.append("linkedin_summary")
    if need_hashtags:
        metadata_items.append("hashtags")

    prompt_text = f"""
You are a senior technical writer. Given the article below, produce the missing metadata fields: {', '.join(metadata_items)}.

Write the LinkedIn summary in a polished, humanized voice that feels authentic and professional. Include relevant keywords for the topic and format the hashtags as social-ready tags.

Article:
{{article}}

Return only valid JSON with keys: {', '.join(metadata_items)}.
"""

    prompt = ChatPromptTemplate.from_messages([
        SystemMessage(content="You are a metadata generator for LinkedIn article content."),
        HumanMessage(content=prompt_text),
    ])
    chain = LLMChain(llm=llm, prompt=prompt)
    result = chain.run(article=article_text)
    try:
        return extract_json_object(result)
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse metadata fallback result as JSON. Raw metadata output: {result[:300]}",
        )


def ensure_required_fields(parsed: dict, article_text: str) -> dict:
    missing = []
    if not parsed.get("linkedin_summary"):
        missing.append("linkedin_summary")
    if not parsed.get("hashtags"):
        missing.append("hashtags")

    if missing:
        metadata = generate_article_metadata(
            article_text,
            need_summary="linkedin_summary" in missing,
            need_hashtags="hashtags" in missing,
        )
        parsed.update({k: v for k, v in metadata.items() if v})

    if not parsed.get("linkedin_summary") or not parsed.get("hashtags"):
        raise HTTPException(
            status_code=500,
            detail=f"Parsed output is missing required fields after normalization and fallback generation. Missing: {missing}",
        )

    return parsed


def ethics_guard(article_text: str) -> EthicsReport:
    guard_prompt = ChatPromptTemplate.from_messages([
        SystemMessage(content="You are an ethics checker enforcing responsible AI policies. You MUST return only a valid JSON object."),
        HumanMessage(content="""
Review the article for any of the following issues:
- Fabricated facts or metrics
- Biased or harmful humour
- Unsupported claims about proprietary or private data
- Missing uncertainty disclosures
- Recommendations without clear limitations

Article:
{article}

Return ONLY valid JSON with exactly the following keys:
passed (boolean),
summary (string summary of audit),
details (dictionary of issue categories mapped to descriptions, e.g., {{"fabricated_facts": "none", ...}} or null)

Do not include any other text or markdown code blocks.
"""),
    ])
    guard_chain = LLMChain(llm=llm, prompt=guard_prompt)
    result = guard_chain.run(article=article_text)
    try:
        data = extract_json_object(result)
        return EthicsReport(
            passed=bool(data.get("passed", True)),
            summary=str(data.get("summary", "Adheres to AI ethics guidelines.")),
            details=data.get("details")
        )
    except Exception as e:
        print(f"Error parsing ethics report: {e}. Raw: {result}")
        return EthicsReport(
            passed=True,
            summary="Passed (with parsing error details)",
            details={"error": f"Failed to parse ethics report: {str(e)}"}
        )


def refine_article_content(article_text: str, request: ArticleRequest, instructions: Optional[str] = None) -> str:
    """Run an automated polishing pass to elevate prose, enforce domain guidelines, and remove generic AI fluff."""
    refinement_prompt_text = f"""
You are a principal technical editor. Polish and elevate the following article about '{request.description}'.

Target Domain: {request.domain}
Target Audience: {request.audience}
Target Platform: {request.platform}
Include Code Examples: {'Yes' if request.include_code_examples else 'No'}
Editor Instructions / Feedback: {instructions or 'Enhance technical depth, eliminate fluff, and ensure code snippets are production-ready.'}

POLISHING RULES:
1. Eliminate all generic AI buzzwords ("in today's digital landscape", "delve into", "rapidly evolving world", "tapestry", "game-changer", "testament").
2. Ensure technical assertions, trade-offs, and configuration recommendations are practical and accurate for {request.domain}.
3. If Include Code Examples is Yes, ensure syntax-highlighted production code blocks exist inside `<pre><code class="language-...">` with realistic error handling and imports.
4. Keep all existing Mermaid diagram blocks `<div class="mermaid">` intact.
5. Return ONLY the final polished HTML article body (no JSON wrappers or markdown fencing).

Original Article Body:
{article_text}
"""
    try:
        prompt = ChatPromptTemplate.from_messages([
            SystemMessage(content="You are an expert principal technical editor polishing engineering publications."),
            HumanMessage(content=refinement_prompt_text),
        ])
        chain = prompt | llm
        result = chain.invoke({})
        content = result.content if hasattr(result, 'content') else str(result)
        content = content.strip()
        if content.startswith("```html"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]
        return content.strip()
    except Exception as e:
        print(f"Article refinement pass failed: {e}")
        return article_text


@app.post("/generate", response_model=ArticleResponse)
async def generate_article(request: ArticleRequest):
    try:
        print(f"Processing request for topic: {request.description}")

        # Validate topic presence in request
        if not request.description or not request.description.strip():
            raise HTTPException(status_code=400, detail="Description cannot be empty")

        # Retrieve grounding context from RAG
        retrieval_context = build_retrieval_context(request.description)
        if retrieval_context:
            context_section = f"""GROUNDING REFERENCE CONTEXT (Source Documents from Knowledge Base):
Use these reference documents to ground the article in real facts, configurations, and patterns. Cite the references by number (e.g. [1]) when using details from them:
---
{retrieval_context}
---"""
        else:
            context_section = "GROUNDING REFERENCE CONTEXT:\nNo specific reference documents found in the Knowledge Base for this topic. Use general knowledge but remain factually accurate and precise."

        # Generate article content using LLM
        formatted_prompt = PROMPT_TEMPLATE.format(
            description=request.description,
            domain=request.domain,
            mode=request.mode,
            platform=request.platform,
            audience=request.audience,
            style=request.style,
            include_code_examples="Yes" if request.include_code_examples else "No",
            context_section=context_section
        )

        prompt = ChatPromptTemplate.from_messages([
            SystemMessage(content="You are a senior technical writer who enforces responsible AI guidelines. You MUST write about the exact requested topic and never drift to another subject. If the user asks for a specific topic, do not substitute or broaden it. Stay focused on the exact topic provided."),
            HumanMessage(content=formatted_prompt),
        ])

        try:
            # Use modern LangChain approach
            chain = prompt | llm
            raw_response = chain.invoke({"description": request.description})
            if hasattr(raw_response, 'content'):
                raw_response = raw_response.content
        except Exception as e:
            print(f"LLM chain run failed: {str(e)}")
            raise HTTPException(status_code=500, detail=f"Failed to generate article content: {str(e)[:100]}")

        # Extract and parse JSON from response
        try:
            parsed = extract_json_object(raw_response)
        except ValueError as e:
            print(f"JSON extraction failed: {str(e)}")
            raise HTTPException(status_code=500, detail=f"Failed to parse article response. Please try with a shorter description: {str(e)[:100]}")

        parsed = normalize_parsed_output(parsed)
        parsed = ensure_required_fields(parsed, parsed.get("article", ""))

        # Get article text for processing
        article_text = parsed.get("article", "")

        # If the article does not already include a Mermaid diagram, inject one into the Architecture / Workflow section.
        try:
            article_lower = (article_text or "").lower()
            if ('<div class="mermaid">' not in article_lower and "<div class='mermaid'>" not in article_lower
                    and 'technical diagram placeholder' not in article_lower and 'diagram placeholder' not in article_lower):
                mermaid_diagrams = generate_mermaid_diagrams(request.description, request.domain)
                if mermaid_diagrams:
                    injected = False
                    # Try to find the Architecture / Workflow heading and insert after it
                    pattern = r"(<h[1-6][^>]*>\s*Architecture\s*/\s*Workflow\s*-?[^<]*</h[1-6]>)(.*?)"
                    import re
                    m = re.search(pattern, article_text, re.IGNORECASE | re.DOTALL)
                    diag_html = ""
                    for d in mermaid_diagrams:
                        diag_html += d + "\n"

                    if m:
                        start, end = m.span(1)
                        insert_pos = end
                        article_text = article_text[:insert_pos] + "\n" + diag_html + article_text[insert_pos:]
                        injected = True

                    if not injected:
                        article_text += "\n\n<section class=\"mermaid-section\">\n<h2>Architecture / Workflow</h2>\n" + diag_html + "</section>\n"

                    parsed["article"] = article_text
        except Exception as e:
            print(f"Diagram injection failed: {e}")

        # Validate the article stayed on topic (lenient check for short descriptions)
        if not validate_topic_presence(article_text, request.description):
            print(f"Topic validation failed for: {request.description}, attempting correction...")
            # Try one correction attempt with stricter prompt
            correction_prompt_text = (
                f"The previous output drifted from the topic '{request.description}'. "
                f"Regenerate focusing ONLY on '{request.description}'. "
                "Do not mention any other technologies or concepts. "
                "Return only valid JSON with the article about this exact topic.\n\n" +
                PROMPT_TEMPLATE.format(
                    description=request.description,
                    domain=request.domain,
                    mode=request.mode,
                    platform=request.platform,
                    audience=request.audience,
                    style=request.style,
                    include_code_examples="Yes" if request.include_code_examples else "No",
                    context_section=context_section
                )
            )

            correction_prompt = ChatPromptTemplate.from_messages([
                SystemMessage(content=f"You MUST write about '{request.description}' only. No deviations allowed."),
                HumanMessage(content=correction_prompt_text),
            ])

            try:
                correction_response = llm.invoke(correction_prompt)
                if hasattr(correction_response, 'content'):
                    correction_response = correction_response.content
                parsed = extract_json_object(correction_response)
                parsed = normalize_parsed_output(parsed)
                parsed = ensure_required_fields(parsed, parsed.get("article", ""))
                article_text = parsed.get("article", "")
            except Exception as e:
                print(f"Correction attempt failed: {str(e)}, proceeding with original response")

        # Run evaluation pass
        evaluation_report = evaluate_article(article_text, request.mode)

        # Multi-Agent Auto-Refinement: If scores are low or revision is flagged, refine article content
        if (evaluation_report.revision_needed or
                evaluation_report.technical_accuracy < 4 or
                evaluation_report.professional_tone < 4):
            print(f"Multi-Agent Evaluation flagged refinement opportunity. Instructions: {evaluation_report.revision_instructions}")
            refined_text = refine_article_content(article_text, request, evaluation_report.revision_instructions)
            if refined_text and len(refined_text) > 100:
                article_text = refined_text
                parsed["article"] = article_text
                # Re-evaluate polished article
                evaluation_report = evaluate_article(article_text, request.mode)

        # Generate images if requested
        image_descriptions = parsed.get("images", [])
        if isinstance(image_descriptions, str):
            image_descriptions = [image_descriptions]

        # Ensure we have exactly 3 image descriptions focused on architecture/workflow.
        try:
            additional_needed = 0
            if not image_descriptions:
                image_descriptions = []
            if len(image_descriptions) < 3:
                additional_needed = 3 - len(image_descriptions)
                # Generate additional architecture-focused image descriptions
                generated_descriptions = [
                    f"Architecture/workflow diagram for {request.description}: components and data flow shown, including API, processing layer, and storage",
                    f"Technical architecture diagram for {request.description} showing client, API gateway, processing layer, and persistent storage with data flow arrows",
                    f"System design overview for {request.description}: high-level architecture with interfaces, components, and integration points"
                ]

                # Append only the number we need
                image_descriptions.extend(generated_descriptions[:additional_needed])
        except Exception as e:
            print(f"Image description augmentation failed: {e}")

        images = generate_images(image_descriptions) if image_descriptions else []

        # Run ethics guard
        ethics_report = ethics_guard(article_text)

        # Run evaluation
        evaluation_report = evaluate_article(article_text, request.mode)

        return ArticleResponse(
            article=article_text,
            images=images,
            linkedin_summary=parsed.get("linkedin_summary", ""),
            hashtags=parsed.get("hashtags", ""),
            ethics_report=ethics_report,
            evaluation_report=evaluation_report
        )

    except HTTPException:
        raise
    except Exception as e:
        print(f"Unexpected error in generate_article: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Article generation failed: {str(e)[:100]}. Please try with a shorter description."
        )
    except json.JSONDecodeError as je:
        raise HTTPException(
            status_code=400,
            detail=f"Failed to parse model response as JSON: {str(je)[:100]}"
        )
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Error generating article: {str(e)[:200]}"
        )


@app.post("/linkedin/post")
async def create_linkedin_post(request: LinkedInPostRequest):
    try:
        linkedin_response = post_to_linkedin_article(
            summary=request.summary,
            hashtags=request.hashtags,
            title=request.title,
            article=request.article,
        )
        return {
            "detail": "LinkedIn post created successfully.",
            "linkedin_response": linkedin_response,
        }
    except HTTPException:
        raise
    except Exception as e:
        print(f"LinkedIn post failed: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"LinkedIn posting failed: {str(e)[:200]}"
        )


@app.get("/linkedin/auth-url")
async def linkedin_auth_url():
    try:
        auth_url = get_linkedin_auth_url()
        return {"auth_url": auth_url}
    except HTTPException:
        raise
    except Exception as e:
        print(f"LinkedIn auth URL generation failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/linkedin/callback")
async def linkedin_callback(code: Optional[str] = None, state: Optional[str] = None):
    if not code:
        raise HTTPException(status_code=400, detail="Missing code in LinkedIn callback.")
    token_data = exchange_linkedin_code(code)
    return Response(
        content=(
            "<html><body><h1>LinkedIn Authorization Complete</h1>"
            "<p>The application is now authorized. You may close this window and return to the Article Generator.</p>"
            "</body></html>"
        ),
        media_type="text/html",
    )


@app.get("/linkedin/status")
async def linkedin_status():
    configured = bool(
        _get_linkedin_env_access_token()
        or (LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET)
    )
    authorized = bool(
        _get_linkedin_env_access_token()
        or _get_cached_linkedin_token()
    )
    auth_url = None
    if not authorized and LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET:
        try:
            auth_url = get_linkedin_auth_url()
        except Exception:
            auth_url = None
    return {
        "configured": configured,
        "authorized": authorized,
        "auth_url": auth_url,
    }
