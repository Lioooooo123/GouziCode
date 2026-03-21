"""Public API for the memory subsystem.

Maintains backward compatibility with the old MemoryManager interface
(save / recall / list_memories / delete) while backing everything with
SQLite + semantic search.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from agent.memory.embeddings import EmbeddingProvider, NoopEmbedding
from agent.memory.index import MemoryIndex
from agent.memory.store import CATEGORIES, DB_NAME, MemoryStore


class MemoryManager:
    def __init__(
        self,
        base_dir: Path,
        embedding_provider: Optional[EmbeddingProvider] = None,
    ):
        self.dir = base_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self._store = MemoryStore(base_dir / DB_NAME)
        self._emb = embedding_provider or NoopEmbedding()
        self.index = MemoryIndex(
            store=self._store,
            embedding_provider=self._emb,
        )
        self._maybe_reembed()

    # ── Public API (backward-compatible) ──────────────────────────────

    def save(
        self,
        category: str,
        key: str,
        content: str,
        importance: float = 0.7,
        source: str = "tool",
    ) -> str:
        category = self._validate_category(category)

        # Compute embedding
        embedding = self._emb.embed(content)

        # Check for duplicates — update instead of creating new
        dup = self.index.find_duplicate(category, content, threshold=0.9)
        if dup and dup.key == key:
            # Same key, same category — just update
            self._store.save(
                category=category,
                key=key,
                content=content,
                embedding=embedding,
                importance=importance,
                source=source,
            )
            return f"已更新 [{category}/{key}]"

        self._store.save(
            category=category,
            key=key,
            content=content,
            embedding=embedding,
            importance=importance,
            source=source,
        )

        # Enforce capacity after saving
        self.index.enforce_capacity()

        return f"已记住 [{category}/{key}]"

    def recall(self, query: str) -> str:
        """Semantic search across all memories."""
        results = self.index.query(query, top_k=10)
        if not results:
            return f"没有找到与「{query}」相关的记忆。"
        lines = []
        for sm in results:
            e = sm.entry
            lines.append(f"[{e.category}/{e.key}] {e.content}")
        return "\n".join(lines)

    def list_memories(self, category: str | None = None) -> str:
        cats = [self._validate_category(category)] if category else list(CATEGORIES)
        lines: list[str] = []
        for cat in cats:
            entries = self._store.by_category(cat)
            if not entries:
                continue
            lines.append(f"── {cat} ──")
            for e in entries:
                preview = e.content[:60]
                lines.append(f"  {e.key}: {preview}")
        return "\n".join(lines) if lines else "还没有任何记忆。"

    def delete(self, category: str, key: str) -> str:
        category = self._validate_category(category)
        if self._store.delete(category, key):
            return f"已忘记 [{category}/{key}]"
        return f"没有找到记忆 [{category}/{key}]。"

    def clear_category(self, category: str) -> str:
        category = self._validate_category(category)
        deleted = self._store.delete_category(category)
        if deleted <= 0:
            return f"分类「{category}」下没有记忆。"
        return f"已清空分类「{category}」下的 {deleted} 条记忆。"

    # ── For runtime integration ───────────────────────────────────────

    def build_context_block(self, user_text: str, token_budget: int = 1500) -> str:
        """Build memory injection block for the system prompt."""
        return self.index.build_context_block(user_text, token_budget)

    def memory_count(self) -> int:
        return self._store.count()

    def close(self) -> None:
        self._store.close()

    # ── Embedding migration ───────────────────────────────────────────

    def _maybe_reembed(self) -> None:
        """Re-embed all memories if the embedding model changed."""
        # Detect the current model's fingerprint (class name + model id)
        model_key = type(self._emb).__name__
        if hasattr(self._emb, "_model"):
            model_key += f":{self._emb._model}"

        stored_key = self._store.get_meta("embedding_model")
        if stored_key == model_key:
            return  # same model, nothing to do

        if isinstance(self._emb, NoopEmbedding):
            # No real embedding provider — just record and skip
            self._store.set_meta("embedding_model", model_key)
            return

        # Model changed — clear old embeddings and re-embed
        count = self._store.clear_all_embeddings()
        if count > 0:
            import threading
            thread = threading.Thread(
                target=self._reembed_all,
                daemon=True,
                name="reembed",
            )
            thread.start()

        self._store.set_meta("embedding_model", model_key)

    def _reembed_all(self) -> None:
        """Background: re-embed all memories with the new model."""
        entries = self._store.entries_without_embedding()
        for entry in entries:
            try:
                emb = self._emb.embed(entry.content)
                if emb:
                    self._store.update_embedding(entry.id, emb)
            except Exception:
                pass  # best-effort, don't crash

    # ── Internal ──────────────────────────────────────────────────────

    @staticmethod
    def _validate_category(category: str) -> str:
        cat = category.strip().lower()
        if cat not in CATEGORIES:
            raise ValueError(
                f"未知分类「{cat}」，可选: {', '.join(CATEGORIES)}"
            )
        return cat
