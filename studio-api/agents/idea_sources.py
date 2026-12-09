from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import json
import os
import re
from threading import Lock
import time
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from defusedxml import ElementTree


# Name, search domain, category, source class, optional public feed.
SOURCES = (
    ("Microsoft Learn", "learn.microsoft.com", "Azure", "official", ""),
    ("Azure Updates", "azure.microsoft.com/updates", "Azure", "release", "https://azure.microsoft.com/en-us/updates/feed/"),
    ("Azure Blog", "azure.microsoft.com/blog", "Azure", "official", "https://azure.microsoft.com/en-us/blog/feed/"),
    ("Microsoft Tech Community", "techcommunity.microsoft.com", "Azure", "community", ""),
    ("OpenAI", "openai.com", "GenAI", "official", "https://openai.com/news/rss.xml"),
    ("Anthropic", "anthropic.com", "Agentic AI", "official", ""),
    ("Google DeepMind", "deepmind.google", "AI", "official", "https://deepmind.google/blog/rss.xml"),
    ("Nvidia AI", "developer.nvidia.com/blog", "AI", "official", "https://developer.nvidia.com/blog/feed/"),
    ("Hugging Face", "huggingface.co/blog", "LLMOps", "official", "https://huggingface.co/blog/feed.xml"),
    ("LangChain", "blog.langchain.com", "Agentic AI", "official", "https://blog.langchain.com/rss/"),
    ("CrewAI", "crewai.com", "Agentic AI", "official", ""),
    ("React", "react.dev/blog", "ReactJS", "official", ""),
    ("Vercel", "vercel.com/blog", "NextJS", "official", ""),
    ("Next.js", "nextjs.org/blog", "NextJS", "official", ""),
    ("Kubernetes", "kubernetes.io/blog", "Kubernetes", "official", "https://kubernetes.io/feed.xml"),
    ("CNCF", "cncf.io/blog", "Cloud Architecture", "official", "https://www.cncf.io/blog/feed/"),
    (".NET Blog", "devblogs.microsoft.com/dotnet", ".NET", "official", "https://devblogs.microsoft.com/dotnet/feed/"),
    ("GitHub Trending", "github.com/trending", "Software Architecture", "community", ""),
    ("GitHub Releases · React", "github.com/facebook/react", "ReactJS", "release", "https://github.com/facebook/react/releases.atom"),
    ("GitHub Releases · Next.js", "github.com/vercel/next.js", "NextJS", "release", "https://github.com/vercel/next.js/releases.atom"),
    ("GitHub Releases · .NET", "github.com/dotnet/runtime", ".NET", "release", "https://github.com/dotnet/runtime/releases.atom"),
    ("Microsoft Documentation Updates", "learn.microsoft.com", "Azure", "release", ""),
    ("Azure Service Updates", "azure.microsoft.com/updates", "Azure", "release", ""),
    ("Medium", "medium.com", "Software Architecture", "editorial", ""),
    ("HackerNoon", "hackernoon.com", "Software Architecture", "editorial", "https://hackernoon.com/feed"),
    ("Dev.to", "dev.to", "Software Architecture", "editorial", ""),
    ("LinkedIn", "linkedin.com/posts", "Engineering Leadership", "community", ""),
    ("Reddit", "reddit.com", "Software Architecture", "community", ""),
    ("Stack Overflow", "stackoverflow.com", "Software Architecture", "community", ""),
)
MAX_BYTES = 2_000_000
SEARCH_LOCK = Lock()
SEARCH_LAST = 0.0


def clean(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", str(value or ""))).split())


def _request(client, url, params=None, headers=None):
    with client.stream("GET", url, params=params, headers=headers) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            if len(body) + len(chunk) > MAX_BYTES:
                raise ValueError("Ideation source response exceeded its limit")
            body.extend(chunk)
        return bytes(body)


def _date(value):
    if not value:
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            timestamp = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    return timestamp.replace(tzinfo=timestamp.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat()


def signal(source, category, kind, title, url, date=None, description="", engagement=None):
    parsed = urlsplit(url or "")
    title = clean(title)[:220]
    if not title or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return None
    return {"source": source, "category": category, "kind": kind, "title": title, "url": url[:900],
            "date": _date(date), "description": clean(description)[:380], "engagement": engagement}


def feed(client, source):
    name, _, category, kind, url = source
    root = ElementTree.fromstring(_request(client, url))
    result = []
    for entry in (root.findall(".//item") or root.findall("{*}entry"))[:16]:
        def field(*names):
            return next((text for key in names if (text := entry.findtext(f"{{*}}{key}"))), "")
        url = field("link") or next((node.get("href", "") for node in entry.findall("{*}link") if node.get("rel", "alternate") == "alternate"), "")
        result.append(signal(name, category, kind, field("title"), url, field("pubDate", "published", "updated"), field("description", "summary")))
    return result


def search(client, source, query, token):
    global SEARCH_LAST
    name, domain, category, kind, _ = source
    with SEARCH_LOCK:
        time.sleep(max(0.0, 1.0 - (time.monotonic() - SEARCH_LAST)))
        SEARCH_LAST = time.monotonic()
        body = _request(client, "https://api.search.brave.com/res/v1/web/search",
                        {"q": f"site:{domain} {query}"[:350], "count": 5, "freshness": "pm"},
                        {"X-Subscription-Token": token})
    entries = json.loads(body).get("web", {}).get("results", [])
    return [signal(name, category, kind, item.get("title"), item.get("url"), item.get("page_age"), item.get("description")) for item in entries]


def devto(client):
    rows = json.loads(_request(client, "https://dev.to/api/articles", {"top": 7, "per_page": 18}))
    return [signal("Dev.to", "Software Architecture", "editorial", row.get("title"), row.get("url"),
                   row.get("published_at"), row.get("description"), row.get("public_reactions_count")) for row in rows]


def github(client, now):
    since = (now - timedelta(days=14)).date().isoformat()
    rows = json.loads(_request(client, "https://api.github.com/search/repositories",
                               {"q": f"created:>{since} stars:>20", "sort": "stars", "per_page": 15},
                               {"Accept": "application/vnd.github+json"})).get("items", [])
    return [signal("GitHub repository discovery", "Software Architecture", "community", row.get("full_name"), row.get("html_url"),
                   row.get("created_at"), row.get("description"), row.get("stargazers_count")) for row in rows]


def stackoverflow(client, query, now):
    params = {"site": "stackoverflow", "order": "desc", "sort": "votes", "pagesize": 12,
              "fromdate": int((now - timedelta(days=21)).timestamp())}
    params["q" if query else "tagged"] = query or "python;javascript;c#;azure"
    rows = json.loads(_request(client, "https://api.stackexchange.com/2.3/search/advanced", params)).get("items", [])
    return [signal("Stack Overflow", "Software Architecture", "community", row.get("title"), row.get("link"),
                   datetime.fromtimestamp(row["creation_date"], timezone.utc).isoformat(), ", ".join(row.get("tags", [])), row.get("score"))
            for row in rows]


def inspect_editorial_structure(client, item):
    try:
        url = urlsplit(item["url"])
        domains = {"Medium": "medium.com", "HackerNoon": "hackernoon.com", "Dev.to": "dev.to"}
        domain = domains.get(item["source"])
        if not domain or url.hostname not in {domain, "www." + domain} or url.port:
            return
        body = _request(client, item["url"], headers={"Accept": "text/html"})
        soup = BeautifulSoup(body, "html.parser")
        article = soup.select_one("#article-body, .article-body, article, main")
        if article and len(article.get_text(strip=True)) >= 300:
            item["structure"] = {"sections": min(40, len(article.select("h2, h3"))),
                                 "code_examples": min(30, len(article.select("pre"))),
                                 "lists": min(30, len(article.select("ol, ul")))}
    except (httpx.HTTPError, ValueError):
        return


def collect(query, now):
    token = os.getenv("BRAVE_SEARCH_API_KEY")
    with httpx.Client(timeout=6, follow_redirects=True, max_redirects=3,
                      headers={"User-Agent": "TechnicalContentStudio/1.0", "Accept": "application/rss+xml, application/atom+xml, application/json, */*"}) as client:
        adapters = [(source[0], lambda source=source: feed(client, source)) for source in SOURCES if source[4]]
        adapters.extend((("Dev.to", lambda: devto(client)), ("GitHub discovery", lambda: github(client, now)),
                         ("Stack Overflow", lambda: stackoverflow(client, query, now))))
        if token:
            adapters.extend((source[0], lambda source=source: search(client, source, query or source[2] + " engineering updates", token))
                            for source in SOURCES if query or not source[4])

        def fetch(adapter):
            name, run = adapter
            try:
                return name, [item for item in run() if item], True
            except Exception:
                return name, [], False

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(fetch, adapters))
        for name in ("Medium", "HackerNoon", "Dev.to"):
            examples = [item for _, batch, _ in results for item in batch if item["source"] == name]
            if examples:
                # Only inspect publicly returned article pages without following redirects.
                with httpx.Client(timeout=4, follow_redirects=False, headers={"User-Agent": "TechnicalContentStudio/1.0"}) as direct:
                    inspect_editorial_structure(direct, max(examples, key=lambda item: item["engagement"] or 0))
    healthy = sorted({name for name, _, ok in results if ok})
    unavailable = sorted({name for name, _, ok in results if not ok} - set(healthy))
    unique = {}
    for _, batch, _ in results:
        for item in batch:
            unique.setdefault(item["url"].split("#", 1)[0].rstrip("/"), item)
    return list(unique.values()), {"available": healthy, "unavailable": unavailable, "indexed_search": bool(token)}
