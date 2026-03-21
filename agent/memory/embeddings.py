"""Embedding abstraction with cosine similarity and keyword fallback.

Provides a uniform interface for generating text embeddings via Gemini or
OpenAI, plus a pure-Python cosine similarity function and a Chinese-aware
keyword similarity fallback for providers without embedding support.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from typing import List, Optional


# ── Abstract interface ───────────────────────────────────────────────

class EmbeddingProvider(ABC):
    @abstractmethod
    def embed(self, text: str) -> Optional[List[float]]:
        """Return an embedding vector, or None on failure."""
        ...

    def embed_batch(self, texts: List[str]) -> List[Optional[List[float]]]:
        return [self.embed(t) for t in texts]


class NoopEmbedding(EmbeddingProvider):
    """Fallback when no embedding API is available (e.g. Anthropic)."""

    def embed(self, text: str) -> Optional[List[float]]:
        return None


# ── Gemini embedding ─────────────────────────────────────────────────

class GeminiEmbedding(EmbeddingProvider):
    def __init__(self, client, model: str = "gemini-embedding-001"):
        self._client = client
        self._model = model

    def embed(self, text: str) -> Optional[List[float]]:
        try:
            result = self._client.models.embed_content(
                model=self._model,
                contents=text,
            )
            return list(result.embeddings[0].values)
        except Exception:
            return None


# ── OpenAI embedding ─────────────────────────────────────────────────

class OpenAIEmbedding(EmbeddingProvider):
    def __init__(self, client, model: str = "text-embedding-3-small"):
        self._client = client
        self._model = model

    def embed(self, text: str) -> Optional[List[float]]:
        try:
            result = self._client.embeddings.create(
                model=self._model,
                input=text,
            )
            return list(result.data[0].embedding)
        except Exception:
            return None


# ── Similarity functions ─────────────────────────────────────────────

def cosine_similarity(a: List[float], b: List[float]) -> float:
    """Cosine similarity between two vectors. Returns 0.0 on degenerate input."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a < 1e-9 or norm_b < 1e-9:
        return 0.0
    return dot / (norm_a * norm_b)


def keyword_similarity(query: str, text: str) -> float:
    """Chinese-aware keyword similarity using character bigram overlap.

    Effective for Chinese text since individual characters carry meaning.
    Also works for mixed Chinese/English content.
    """
    q_bigrams = _char_bigrams(query)
    t_bigrams = _char_bigrams(text)
    if not q_bigrams or not t_bigrams:
        # Fallback: simple substring check
        return 0.5 if query.lower() in text.lower() else 0.0
    overlap = q_bigrams & t_bigrams
    # Jaccard-like but biased toward query coverage
    return len(overlap) / len(q_bigrams) if q_bigrams else 0.0


def _char_bigrams(text: str) -> set:
    """Extract character bigrams, filtering out whitespace and punctuation."""
    cleaned = re.sub(r"[\s\u3000-\u303F\uFF00-\uFFEF，。！？、；：""''【】（）]+", "", text.lower())
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i:i + 2] for i in range(len(cleaned) - 1)}


# ── Factory ──────────────────────────────────────────────────────────

def create_embedding_provider(provider) -> EmbeddingProvider:
    """Create an EmbeddingProvider from an existing chat Provider instance."""
    name = getattr(provider, "name", "")
    if name == "gemini":
        client = getattr(provider, "client", None)
        if client:
            return GeminiEmbedding(client)
    elif name == "openai":
        client = getattr(provider, "client", None)
        if client:
            return OpenAIEmbedding(client)
    return NoopEmbedding()
