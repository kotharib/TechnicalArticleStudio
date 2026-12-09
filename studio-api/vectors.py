import hashlib
import os
import re
from collections import Counter
from uuid import NAMESPACE_URL, uuid5

import httpx

URL = os.getenv("STUDIO_QDRANT_URL", "").rstrip("/")
MODEL = os.getenv("STUDIO_EMBEDDING_MODEL", "nomic-embed-text")
OLLAMA = os.getenv("STUDIO_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
DOMAINS = {
    "AI": "ai_articles", "Agentic AI": "agentic_ai", "LLMs": "ai_articles", "RAG": "ai_articles",
    "Azure Cloud": "azure_cloud", "Azure AI Services": "azure_cloud", "Azure OpenAI": "azure_cloud",
    "Azure Architecture": "architecture_patterns", "ReactJS": "reactjs", "NextJS": "reactjs",
    "TypeScript": "reactjs", "Python": "python", "Microservices": "architecture_patterns",
    "Cloud Native Development": "architecture_patterns", "DevOps": "architecture_patterns", "Kubernetes": "architecture_patterns",
    ".NET": "dotnet", "C#": "dotnet", "Architecture": "architecture_patterns", "Data Engineering": "data_engineering",
}


def _qdrant(method, path, payload=None):
    headers = {"api-key": os.environ["STUDIO_QDRANT_KEY"]} if os.getenv("STUDIO_QDRANT_KEY") else {}
    response = httpx.request(method, URL + path, json=payload, headers=headers, timeout=20)
    response.raise_for_status()
    return response.json()["result"]


def _embed(texts):
    response = httpx.post(OLLAMA + "/api/embed", json={"model": MODEL, "input": texts}, timeout=60)
    response.raise_for_status()
    return response.json()["embeddings"]


def _sparse(text):
    counts = Counter(int.from_bytes(hashlib.blake2s(word.encode(), digest_size=4).digest(), "big")
                     for word in re.findall(r"\b[a-z0-9]{2,}\b", text.lower()))
    return {"indices": list(counts), "values": list(counts.values())}


def _collection(domain, size):
    key = hashlib.sha256(f"{domain}:{MODEL}:{size}".encode()).hexdigest()[:20]
    path = f"/collections/{domain}_{key}"
    try:
        _qdrant("GET", path)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404:
            raise
        try:
            _qdrant("PUT", path, {"vectors": {"dense": {"size": size, "distance": "Cosine"}}, "sparse_vectors": {"terms": {}}})
        except httpx.HTTPStatusError:
            _qdrant("GET", path)
    return path


def index_and_search(tenant, domain, query, sources):
    if not URL:
        return sources
    chunks = []
    for source in sources:
        for start in range(0, len(source["excerpt"]), 1500):
            chunks.append({**source, "excerpt": source["excerpt"][start:start + 1650], "offset": start})
    query_vector, *vectors = _embed([query, *(chunk["excerpt"] for chunk in chunks)])
    path = _collection(DOMAINS.get(domain, domain), len(query_vector))
    if chunks:
        points = [{"id": str(uuid5(NAMESPACE_URL, f"{tenant}:{domain}:{chunk['url']}:{chunk['offset']}")),
                   "vector": {"dense": vector, "terms": _sparse(chunk["excerpt"])},
                   "payload": {**chunk, "tenant": tenant, "domain": domain, "source": chunk["title"],
                               "source_url": chunk["url"], "topic": query, "content_type": "reference",
                               "created_date": chunk["retrieved_date"]}} for chunk, vector in zip(chunks, vectors, strict=True)]
        _qdrant("PUT", path + "/points?wait=true", {"points": points})
    scope = {"must": [{"key": "tenant", "match": {"value": tenant}}, {"key": "domain", "match": {"value": domain}}]}
    searches = [{"using": "dense", "query": query_vector, "filter": scope, "limit": 20}]
    sparse = _sparse(query)
    if sparse["indices"]:
        searches.append({"using": "terms", "query": sparse, "filter": scope, "limit": 20})
    result = _qdrant("POST", path + "/points/query", {
        "prefetch": searches, "query": {"fusion": "rrf"}, "filter": scope, "limit": 12, "with_payload": True,
    })
    grouped = {}
    for point in result["points"]:
        payload = point["payload"]
        source = grouped.setdefault(payload["url"], {key: payload[key] for key in ("url", "title", "retrieved_date")} | {"excerpt": ""})
        source["excerpt"] += payload["excerpt"] + "\n\n"
    return [{"id": f"S{index}", **source} for index, source in enumerate(grouped.values(), 1)] or sources


def index_style(tenant, job_id, signature):
    if URL:
        vector, = _embed([signature])
        path = _collection("author_styles", len(vector))
        _qdrant("PUT", path + "/points?wait=true", {"points": [{"id": job_id, "vector": {"dense": vector, "terms": _sparse(signature)},
                 "payload": {"tenant": tenant, "signature": signature}}]})


def index_engagement(tenant, publication_id, details):
    if not URL:
        return
    summary = f"{details['title']} {details['topic']} {details['profile']} {details['hook']}"
    vector, = _embed([summary])
    path = _collection("engagement_learning", len(vector))
    _qdrant("PUT", path + "/points?wait=true", {"points": [{"id": publication_id,
            "vector": {"dense": vector, "terms": _sparse(summary)}, "payload": {"tenant": tenant, **details}}]})
