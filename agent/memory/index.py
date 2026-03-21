"""Memory search engine: scoring, top-K retrieval, and context injection.

Combines semantic similarity (embedding), time recency, and importance
into a single relevance score. Builds formatted text blocks for injection
into the system prompt with token-budget awareness.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import List, Optional

from agent.memory.embeddings import (
    EmbeddingProvider,
    NoopEmbedding,
    cosine_similarity,
    keyword_similarity,
)
from agent.memory.store import CATEGORIES, MemoryEntry, MemoryStore


@dataclass
class ScoringWeights:
    semantic: float = 0.50
    recency: float = 0.25
    importance: float = 0.25


@dataclass
class ScoredMemory:
    entry: MemoryEntry
    score: float


# ── Constants ────────────────────────────────────────────────────────

_RECENCY_LAMBDA = 0.03  # half-life ≈ 23 days
_CHARS_PER_TOKEN = 1.5  # rough estimate for Chinese text
_MAX_MEMORIES = 500


class MemoryIndex:
    def __init__(
        self,
        store: MemoryStore,
        embedding_provider: Optional[EmbeddingProvider] = None,
        weights: Optional[ScoringWeights] = None,
    ):
        self.store = store
        self.emb = embedding_provider or NoopEmbedding()
        self.weights = weights or ScoringWeights()

    # ── Core query ───────────────────────────────────────────────────

    def query(self, text: str, top_k: int = 10) -> List[ScoredMemory]:
        """Return top-K memories ranked by combined relevance score."""
        all_memories = self.store.all()
        if not all_memories:
            return []

        query_emb = self.emb.embed(text)
        scored = []
        for entry in all_memories:
            score = self._score(entry, text, query_emb)
            scored.append(ScoredMemory(entry=entry, score=score))

        scored.sort(key=lambda s: s.score, reverse=True)
        # Bump access count for returned memories
        for sm in scored[:top_k]:
            self.store.update_access(sm.entry.id)
        return scored[:top_k]

    # ── Context building for system prompt injection ─────────────────

    def build_context_block(self, user_text: str, token_budget: int = 1500) -> str:
        """Build the memory injection block for the system prompt."""
        if self.store.count() == 0:
            return self._cold_start_block()

        parts = []
        used_tokens = 0

        # 1. Bootstrap: always-on user summary
        bootstrap = self._build_bootstrap()
        if bootstrap:
            bootstrap_tokens = self._estimate_tokens(bootstrap)
            parts.append(bootstrap)
            used_tokens += bootstrap_tokens

        # 2. Query-specific relevant memories
        remaining_budget = token_budget - used_tokens
        if remaining_budget > 50 and user_text.strip():
            relevant = self.query(user_text, top_k=8)
            # Filter out memories already in bootstrap
            bootstrap_ids = self._bootstrap_ids()
            for sm in relevant:
                if sm.entry.id in bootstrap_ids:
                    continue
                line = f"[{sm.entry.category}/{sm.entry.key}] {sm.entry.content}"
                line_tokens = self._estimate_tokens(line)
                if used_tokens + line_tokens > token_budget:
                    break
                parts.append(line)
                used_tokens += line_tokens

        if not parts:
            return self._cold_start_block()

        header = "\n# 关于这位用户的记忆\n"
        return header + "\n".join(parts)

    # ── Capacity management ──────────────────────────────────────────

    def enforce_capacity(self) -> int:
        """Evict lowest-scored memories if over capacity. Returns count evicted."""
        count = self.store.count()
        if count <= _MAX_MEMORIES:
            return 0
        n_evict = count - _MAX_MEMORIES + 50  # evict to 50 below cap
        all_memories = self.store.all()
        scored = []
        for entry in all_memories:
            score = self._base_score(entry)
            scored.append((entry, score))
        scored.sort(key=lambda x: x[1])
        to_evict = [entry.id for entry, _ in scored[:n_evict]]
        return self.store.evict_ids(to_evict)

    # ── Duplicate detection ──────────────────────────────────────────

    def find_duplicate(
        self, category: str, content: str, threshold: float = 0.9
    ) -> Optional[MemoryEntry]:
        """Find an existing memory in the same category that's too similar."""
        candidates = self.store.by_category(category)
        query_emb = self.emb.embed(content)
        for entry in candidates:
            if query_emb and entry.embedding:
                sim = cosine_similarity(query_emb, entry.embedding)
            else:
                sim = keyword_similarity(content, entry.content)
            if sim >= threshold:
                return entry
        return None

    # ── Internal scoring ─────────────────────────────────────────────

    def _score(
        self,
        entry: MemoryEntry,
        query_text: str,
        query_emb: Optional[List[float]],
    ) -> float:
        # Semantic similarity
        if query_emb and entry.embedding:
            sem = cosine_similarity(query_emb, entry.embedding)
        else:
            sem = keyword_similarity(query_text, entry.content)

        rec = self._recency_score(entry.updated_at)
        imp = entry.importance

        w = self.weights
        return w.semantic * sem + w.recency * rec + w.importance * imp

    def _base_score(self, entry: MemoryEntry) -> float:
        """Score without query context (for eviction)."""
        rec = self._recency_score(entry.updated_at)
        return 0.5 * rec + 0.5 * entry.importance

    @staticmethod
    def _recency_score(updated_at: float) -> float:
        days = (time.time() - updated_at) / 86400
        return math.exp(-_RECENCY_LAMBDA * max(0, days))

    # ── Bootstrap context ────────────────────────────────────────────

    def _build_bootstrap(self) -> str:
        """Always-on summary: profile + key people."""
        lines = []
        # Profile
        profiles = self.store.by_category("profile")
        if profiles:
            items = [f"{e.key}: {e.content}" for e in profiles[:5]]
            lines.append("[画像] " + "；".join(items))
        # People
        people = self.store.by_category("people")
        if people:
            items = [f"{e.key} - {e.content}" for e in people[:5]]
            lines.append("[重要的人] " + "；".join(items))
        # Recent milestones
        milestones = self.store.by_category("milestones")
        if milestones:
            items = [f"{e.key}: {e.content}" for e in milestones[:3]]
            lines.append("[重要日期] " + "；".join(items))
        return "\n".join(lines)

    def _bootstrap_ids(self) -> set:
        ids = set()
        for cat in ("profile", "people", "milestones"):
            for entry in self.store.by_category(cat)[:5]:
                ids.add(entry.id)
        return ids

    def _cold_start_block(self) -> str:
        return (
            "\n# 关于这位用户的记忆\n"
            "还没有关于这位用户的记忆。这是一段新的关系。\n"
            "通过自然对话了解他们——名字、近况、心情、重要的人。\n"
            "记住他们分享的信息，用 memory_save 保存。"
        )

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return max(1, int(len(text) / _CHARS_PER_TOKEN))
