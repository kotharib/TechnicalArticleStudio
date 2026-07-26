import os
from pathlib import Path
from typing import Dict, List, Optional

import requests
import chromadb
from langchain_community.embeddings import OpenAIEmbeddings
from langchain_community.vectorstores import Chroma

from article_store import initialize_store

PERSIST_DIR = Path(os.getenv("CHROMA_PERSIST_DIR", Path(__file__).resolve().parent / "chromadb"))
COLLECTION_NAME = os.getenv("CHROMA_COLLECTION_NAME", "article_store")

initialize_store()


def _load_vectorstore() -> Chroma:
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    api_key = os.getenv("OPENAI_API_KEY")
    embeddings = OpenAIEmbeddings(openai_api_key=api_key, openai_api_base=base_url)
    client = chromadb.PersistentClient(path=str(PERSIST_DIR))
    return Chroma(
        client=client,
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=str(PERSIST_DIR),
    )


def add_documents_to_store(documents: List[Dict[str, str]]) -> None:
    if not documents:
        return
    store = _load_vectorstore()
    texts = [doc["text"] for doc in documents]
    metadatas = [{
        "source": doc.get("source", "unknown"),
        "domain": doc.get("domain", "general"),
        "reference_link": doc.get("reference_link", "")
    } for doc in documents]
    ids = [doc.get("id") or f"doc-{i}" for i, doc in enumerate(documents, start=1)]
    store.add_texts(texts=texts, metadatas=metadatas, ids=ids)
    store.persist()


def query_chroma_context(query: str, k: int = 3) -> List[Dict[str, str]]:
    store = _load_vectorstore()
    results = store.similarity_search_with_score(query, k=k)
    contexts = []
    for item, score in results:
        contexts.append({
            "content": item.page_content,
            "metadata": item.metadata,
            "score": score,
        })
    return contexts


def query_tavily_context(query: str, k: int = 3) -> List[Dict[str, str]]:
    base_url = os.getenv("TAVILY_BASE_URL", "").strip() or "https://api.tavily.com/search"
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Tavily is not configured. Set TAVILY_API_KEY.")

    response = requests.post(
        base_url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={"query": query, "top_k": k},
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    results = data.get("results") or data.get("documents") or []
    output = []
    for item in results:
        text = item.get("text") or item.get("content") or item.get("body")
        metadata = item.get("metadata", {})
        if text:
            output.append({"content": text, "metadata": metadata})
    return output


def build_retrieval_context(query: str, k: int = 3) -> tuple[str, list[dict]]:
    use_tavily = os.getenv("USE_TAVILY", "false").lower() == "true"
    try:
        if use_tavily:
            results = query_tavily_context(query, k=k)
        else:
            results = query_chroma_context(query, k=k)
    except Exception:
        results = query_chroma_context(query, k=k)

    if not results:
        return "", []

    context_lines = []
    sources = []
    for i, item in enumerate(results, start=1):
        metadata = item.get("metadata", {})
        source = metadata.get("source", "retrieval")
        domain = metadata.get("domain", "general")
        ref_link = metadata.get("reference_link", "")
        ref_suffix = f" (Link: {ref_link})" if ref_link else ""
        content = item.get("content", "")
        context_lines.append(f"[{i}] Source: {source}{ref_suffix}, Domain: {domain}\n{content}")
        sources.append({
            "source": source,
            "domain": domain,
            "reference_link": ref_link if ref_link else None
        })
    return "\n\n".join(context_lines), sources
