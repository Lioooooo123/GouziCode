"""SQLite-backed memory storage layer.

Schema: single `memories` table with embedding BLOB, importance score,
access tracking, and automatic JSON migration from the old flat-file format.
"""

from __future__ import annotations

import json
import sqlite3
import struct
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

CATEGORIES = ("profile", "people", "milestones", "preferences", "topics")

DB_NAME = "gouzi.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id             TEXT PRIMARY KEY,
    category       TEXT NOT NULL,
    key            TEXT NOT NULL,
    content        TEXT NOT NULL,
    embedding      BLOB,
    importance     REAL DEFAULT 0.5,
    access_count   INTEGER DEFAULT 0,
    created_at     REAL NOT NULL,
    updated_at     REAL NOT NULL,
    last_accessed  REAL,
    source         TEXT DEFAULT 'tool',
    UNIQUE(category, key)
);
CREATE INDEX IF NOT EXISTS idx_mem_category ON memories(category);
CREATE INDEX IF NOT EXISTS idx_mem_updated  ON memories(updated_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass
class MemoryEntry:
    id: str
    category: str
    key: str
    content: str
    embedding: Optional[List[float]] = None
    importance: float = 0.5
    access_count: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    last_accessed: Optional[float] = None
    source: str = "tool"


# ── Embedding serialization ──────────────────────────────────────────

def serialize_embedding(emb: List[float]) -> bytes:
    return struct.pack(f"<{len(emb)}f", *emb)


def deserialize_embedding(data: bytes) -> List[float]:
    n = len(data) // 4
    return list(struct.unpack(f"<{n}f", data))


# ── Store ────────────────────────────────────────────────────────────

class MemoryStore:
    def __init__(self, db_path: Path):
        self._db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._migrate_json_if_needed()

    # ── CRUD ─────────────────────────────────────────────────────────

    def save(
        self,
        category: str,
        key: str,
        content: str,
        embedding: Optional[List[float]] = None,
        importance: float = 0.5,
        source: str = "tool",
    ) -> str:
        now = time.time()
        emb_blob = serialize_embedding(embedding) if embedding else None
        existing = self.get_by_key(category, key)
        if existing:
            self._conn.execute(
                """UPDATE memories
                   SET content=?, embedding=?, importance=?, updated_at=?, source=?
                   WHERE id=?""",
                (content, emb_blob, importance, now, source, existing.id),
            )
            self._conn.commit()
            return existing.id
        mem_id = uuid.uuid4().hex[:12]
        self._conn.execute(
            """INSERT INTO memories
               (id, category, key, content, embedding, importance,
                access_count, created_at, updated_at, last_accessed, source)
               VALUES (?,?,?,?,?,?,0,?,?,NULL,?)""",
            (mem_id, category, key, content, emb_blob, importance, now, now, source),
        )
        self._conn.commit()
        return mem_id

    def get(self, mem_id: str) -> Optional[MemoryEntry]:
        row = self._conn.execute(
            "SELECT * FROM memories WHERE id=?", (mem_id,)
        ).fetchone()
        return self._row_to_entry(row) if row else None

    def get_by_key(self, category: str, key: str) -> Optional[MemoryEntry]:
        row = self._conn.execute(
            "SELECT * FROM memories WHERE category=? AND key=?", (category, key)
        ).fetchone()
        return self._row_to_entry(row) if row else None

    def delete(self, category: str, key: str) -> bool:
        cur = self._conn.execute(
            "DELETE FROM memories WHERE category=? AND key=?", (category, key)
        )
        self._conn.commit()
        return cur.rowcount > 0

    def delete_category(self, category: str) -> int:
        cur = self._conn.execute(
            "DELETE FROM memories WHERE category=?", (category,)
        )
        self._conn.commit()
        return cur.rowcount

    def update_access(self, mem_id: str) -> None:
        self._conn.execute(
            """UPDATE memories
               SET access_count = access_count + 1, last_accessed = ?
               WHERE id = ?""",
            (time.time(), mem_id),
        )
        self._conn.commit()

    def update_embedding(self, mem_id: str, embedding: List[float]) -> None:
        self._conn.execute(
            "UPDATE memories SET embedding=? WHERE id=?",
            (serialize_embedding(embedding), mem_id),
        )
        self._conn.commit()

    # ── Queries ──────────────────────────────────────────────────────

    def all(self) -> List[MemoryEntry]:
        rows = self._conn.execute(
            "SELECT * FROM memories ORDER BY updated_at DESC"
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def by_category(self, category: str) -> List[MemoryEntry]:
        rows = self._conn.execute(
            "SELECT * FROM memories WHERE category=? ORDER BY updated_at DESC",
            (category,),
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def count(self) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]

    # ── Meta (key-value) ────────────────────────────────────────────

    def get_meta(self, key: str) -> Optional[str]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key=?", (key,)
        ).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (key, value),
        )
        self._conn.commit()

    def clear_all_embeddings(self) -> int:
        """Set all embedding BLOBs to NULL. Returns count affected."""
        cur = self._conn.execute(
            "UPDATE memories SET embedding = NULL WHERE embedding IS NOT NULL"
        )
        self._conn.commit()
        return cur.rowcount

    def entries_without_embedding(self) -> List[MemoryEntry]:
        rows = self._conn.execute(
            "SELECT * FROM memories WHERE embedding IS NULL ORDER BY updated_at DESC"
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    # ── Capacity management ──────────────────────────────────────────

    def evict_ids(self, ids: List[str]) -> int:
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        cur = self._conn.execute(
            f"DELETE FROM memories WHERE id IN ({placeholders})", ids
        )
        self._conn.commit()
        return cur.rowcount

    def merge(
        self,
        keep_id: str,
        discard_id: str,
        merged_content: str,
        merged_embedding: Optional[List[float]] = None,
    ) -> None:
        emb_blob = serialize_embedding(merged_embedding) if merged_embedding else None
        self._conn.execute(
            "UPDATE memories SET content=?, embedding=?, updated_at=? WHERE id=?",
            (merged_content, emb_blob, time.time(), keep_id),
        )
        self._conn.execute("DELETE FROM memories WHERE id=?", (discard_id,))
        self._conn.commit()

    # ── JSON migration ───────────────────────────────────────────────

    def _migrate_json_if_needed(self) -> None:
        json_dir = self._db_path.parent
        migrated_any = False
        for cat in CATEGORIES:
            json_path = json_dir / f"{cat}.json"
            if not json_path.exists():
                continue
            try:
                data = json.loads(json_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            for key, entry in data.items():
                content = entry.get("content", "") if isinstance(entry, dict) else str(entry)
                updated = entry.get("updated_at", time.time()) if isinstance(entry, dict) else time.time()
                if not self.get_by_key(cat, key):
                    self._conn.execute(
                        """INSERT INTO memories
                           (id, category, key, content, embedding, importance,
                            access_count, created_at, updated_at, last_accessed, source)
                           VALUES (?,?,?,?,NULL,0.5,0,?,?,NULL,'migrated')""",
                        (uuid.uuid4().hex[:12], cat, key, content, updated, updated),
                    )
                    migrated_any = True
            # Rename old file so migration doesn't repeat
            backup = json_path.with_suffix(".json.bak")
            json_path.rename(backup)
        if migrated_any:
            self._conn.commit()

    # ── Internal ─────────────────────────────────────────────────────

    def _row_to_entry(self, row: tuple) -> MemoryEntry:
        return MemoryEntry(
            id=row[0],
            category=row[1],
            key=row[2],
            content=row[3],
            embedding=deserialize_embedding(row[4]) if row[4] else None,
            importance=row[5],
            access_count=row[6],
            created_at=row[7],
            updated_at=row[8],
            last_accessed=row[9],
            source=row[10],
        )

    def close(self) -> None:
        self._conn.close()
