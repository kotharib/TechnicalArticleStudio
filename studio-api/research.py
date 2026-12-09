import os
import logging
import json
from hashlib import sha256
from tempfile import gettempdir
from datetime import date
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from redis import Redis, RedisError
from trafilatura import extract, extract_metadata

TOPICS = {
    "AI": "https://openai.com/research/",
    "Agentic AI": "https://www.anthropic.com/research/building-effective-agents",
    "LLMs": "https://huggingface.co/docs/transformers/index",
    "RAG": "https://docs.langchain.com/oss/python/langchain/retrieval",
    "Azure Cloud": "https://learn.microsoft.com/en-us/azure/cloud-adoption-framework/",
    "Azure AI Services": "https://learn.microsoft.com/en-us/azure/ai-services/what-are-ai-services",
    "Azure OpenAI": "https://learn.microsoft.com/en-us/azure/ai-services/openai/overview",
    "Azure Architecture": "https://learn.microsoft.com/en-us/azure/architecture/",
    "ReactJS": "https://react.dev/learn",
    "NextJS": "https://nextjs.org/docs",
    "TypeScript": "https://www.typescriptlang.org/docs/handbook/intro.html",
    "Python": "https://docs.python.org/3/tutorial/",
    ".NET": "https://learn.microsoft.com/en-us/dotnet/core/introduction",
    "C#": "https://learn.microsoft.com/en-us/dotnet/csharp/",
    "Architecture": "https://learn.microsoft.com/en-us/azure/architecture/",
    "Data Engineering": "https://learn.microsoft.com/en-us/azure/architecture/data-guide/",
    "Microservices": "https://learn.microsoft.com/en-us/azure/architecture/guide/architecture-styles/microservices",
    "Cloud Native Development": "https://www.cncf.io/about/who-we-are/",
    "DevOps": "https://learn.microsoft.com/en-us/devops/what-is-devops",
    "Kubernetes": "https://kubernetes.io/docs/concepts/overview/",
}
HOSTS = {urlsplit(url).hostname for url in TOPICS.values()} | {
    "openai.com", "platform.openai.com", "developers.openai.com", "anthropic.com", "docs.anthropic.com",
    "deepmind.google", "blog.langchain.com", "docs.crewai.com", "vercel.com", "cncf.io", "www.microsoft.com",
    "developer.nvidia.com", "docs.nvidia.com", "engineering.atspotify.com", "martinfowler.com",
    "azure.microsoft.com", "devblogs.microsoft.com", "techcommunity.microsoft.com", "github.com",
}
MAX_BYTES = 2_000_000
cache = Redis.from_url(os.environ["STUDIO_REDIS_URL"], socket_timeout=2) if os.getenv("STUDIO_REDIS_URL") else None


def crawl4ai_markdown(html, url):
    os.environ.setdefault("CRAWL4_AI_BASE_DIRECTORY", gettempdir())
    os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")
    try:
        from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator
    except ImportError:
        return None
    except OSError:
        logging.exception("Crawl4AI initialization failed")
        return None
    soup = BeautifulSoup(html, "html.parser")
    for noise in soup.select("header, nav, footer, aside, script, style, noscript, form, iframe, [role=navigation], .ads, .advertisement"):
        noise.decompose()
    main = soup.find("main") or soup.find("article")
    if main is None:
        return None
    try:
        return DefaultMarkdownGenerator().generate_markdown(str(main), base_url=url).raw_markdown
    except Exception:
        logging.exception("Crawl4AI extraction failed for %s", urlsplit(url).hostname)
        return None


def allowed(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and parsed.netloc.lower() in HOSTS
    except ValueError:
        return False


def search_authoritative(topic, domain, recent=False):
    api_key = os.getenv("BRAVE_SEARCH_API_KEY")
    if not api_key:
        return []
    params = {"q": f"{topic[:160]} {domain} {'release research engineering' if recent else 'documentation'}", "count": 15}
    if recent:
        params["freshness"] = "pm"
    cache_key = "studio:research:" + sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()
    if cache:
        try:
            cached = cache.get(cache_key)
            if cached:
                return json.loads(cached)
        except (RedisError, ValueError):
            logging.warning("Research cache read failed")
    try:
        response = httpx.get(
            "https://api.search.brave.com/res/v1/web/search",
            params=params,
            headers={"X-Subscription-Token": api_key}, timeout=10,
        )
        response.raise_for_status()
        results = [{"url": item["url"], "title": item.get("title") or item["url"]}
                   for item in response.json().get("web", {}).get("results", []) if allowed(item.get("url", ""))]
        if cache and results:
            try:
                cache.setex(cache_key, 900, json.dumps(results))
            except RedisError:
                logging.warning("Research cache write failed")
        return results
    except (httpx.HTTPError, ValueError, KeyError):
        return []


def discover(topic, domain, links):
    if links:
        return list(dict.fromkeys(links))[:6]
    results = search_authoritative(topic, domain)
    return list(dict.fromkeys([*(item["url"] for item in results), TOPICS[domain]]))[:6]


def scrape(client, url):
    for _ in range(4):
        if not allowed(url):
            return None
        with client.stream("GET", url) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            if "html" not in response.headers.get("content-type", "").lower():
                return None
            payload = bytearray()
            for chunk in response.iter_bytes():
                payload.extend(chunk)
                if len(payload) > MAX_BYTES:
                    return None
        raw = bytes(payload)
        markdown = crawl4ai_markdown(raw, url)
        if not markdown or len(markdown.strip()) < 150:
            markdown = extract(raw, url=url, output_format="markdown", favor_precision=True, deduplicate=True)
        metadata = extract_metadata(raw, default_url=url)
        if not markdown or len(markdown.strip()) < 150:
            soup = BeautifulSoup(raw, "html.parser")
            for noise in soup.select("header, nav, footer, aside, script, style, noscript, form, iframe"):
                noise.decompose()
            main = soup.find("main") or soup.find("article") or soup.body
            if main:
                markdown = main.get_text("\n", strip=True)
        if markdown and len(markdown.strip()) >= 150:
            return {"url": url, "title": (metadata.title if metadata else None) or url,
                    "retrieved_date": date.today().isoformat(), "excerpt": markdown[:16000]}
        return None
    return None


def collect(urls):
    sources = []
    seen = set()
    with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
        for url in urls:
            try:
                source = scrape(client, url)
            except (httpx.HTTPError, ValueError):
                continue
            if source and source["excerpt"] not in seen:
                sources.append({"id": f"S{len(sources) + 1}", **source})
                seen.add(source["excerpt"])
    return sources
