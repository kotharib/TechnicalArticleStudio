import hashlib
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional

DB_PATH = Path(__file__).resolve().parent / "articles.db"

_connection = None


def _get_connection() -> sqlite3.Connection:
    global _connection
    if _connection is None:
        _connection = sqlite3.connect(DB_PATH, check_same_thread=False)
        _connection.row_factory = sqlite3.Row
    return _connection


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def initialize_store() -> None:
    conn = _get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            domain TEXT NOT NULL,
            content TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            reference_link TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.commit()

    cursor = conn.execute("PRAGMA table_info(articles)")
    columns = [row["name"] for row in cursor.fetchall()]

    if "reference_link" not in columns:
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN reference_link TEXT")
            conn.commit()
        except Exception:
            pass

    if "content_hash" not in columns:
        try:
            conn.execute("ALTER TABLE articles ADD COLUMN content_hash TEXT")
            conn.commit()
        except Exception:
            pass


def _find_duplicate(content_hash: str) -> Optional[Dict[str, str]]:
    conn = _get_connection()
    cursor = conn.execute(
        "SELECT id, source, domain FROM articles WHERE content_hash = ?",
        (content_hash,),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def save_article(source: str, domain: str, content: str, reference_link: str = None) -> dict:
    conn = _get_connection()
    content_hash = _content_hash(content)
    duplicate = _find_duplicate(content_hash)
    if duplicate:
        return {
            "status": "duplicate",
            "id": duplicate["id"],
            "source": duplicate["source"],
            "message": f"Document already exists (id={duplicate['id']})",
        }

    cursor = conn.execute(
        "INSERT INTO articles (source, domain, content, content_hash, reference_link) VALUES (?, ?, ?, ?, ?)",
        (source, domain, content, content_hash, reference_link),
    )
    conn.commit()
    return {
        "status": "indexed",
        "id": cursor.lastrowid,
        "source": source,
        "domain": domain,
    }


def get_recent_articles(domain: str, limit: int = 5) -> List[Dict[str, str]]:
    conn = _get_connection()
    cursor = conn.execute(
        "SELECT source, content, reference_link, created_at FROM articles WHERE domain = ? ORDER BY created_at DESC LIMIT ?",
        (domain, limit),
    )
    return [dict(row) for row in cursor.fetchall()]


def delete_articles(ids: List[int]) -> int:
    conn = _get_connection()
    placeholders = ",".join("?" * len(ids))
    cursor = conn.execute(
        f"DELETE FROM articles WHERE id IN ({placeholders})",
        ids,
    )
    conn.commit()
    return cursor.rowcount


def get_all_articles() -> List[Dict[str, str]]:
    conn = _get_connection()
    cursor = conn.execute(
        "SELECT id, source, domain, content, reference_link, created_at FROM articles ORDER BY created_at DESC"
    )
    return [dict(row) for row in cursor.fetchall()]
