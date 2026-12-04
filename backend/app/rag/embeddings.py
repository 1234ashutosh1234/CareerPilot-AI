"""Sentence Transformers embedding service with deterministic offline fallback."""

import asyncio
import hashlib
import math
from functools import lru_cache
from typing import TYPE_CHECKING

from app.core.config import get_settings

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer


@lru_cache(maxsize=1)
def _load_sentence_transformer(model_name: str) -> "SentenceTransformer":
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name)


class EmbeddingService:
    """Generates normalized dense embeddings for resume chunks and search queries."""

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of strings without blocking the async event loop."""
        if not texts:
            return []

        settings = get_settings()
        if settings.embedding_backend == "hash_fallback":
            return [
                _deterministic_hash_embedding(text, dims=settings.embedding_dimensions)
                for text in texts
            ]

        return await asyncio.to_thread(
            _encode_with_sentence_transformer,
            settings.embedding_model_name,
            texts,
        )

    async def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        vectors = await self.embed_texts([text])
        return vectors[0]


def _encode_with_sentence_transformer(model_name: str, texts: list[str]) -> list[list[float]]:
    model = _load_sentence_transformer(model_name)
    embeddings = model.encode(texts, normalize_embeddings=True)
    return [[float(val) for val in row] for row in embeddings]


def _deterministic_hash_embedding(text: str, *, dims: int = 384) -> list[float]:
    """Generate a normalized deterministic n-gram vector for offline tests."""
    vec = [0.0] * dims
    tokens = [tok.strip(".,:;()[]{}").lower() for tok in text.split() if tok.strip()]
    if not tokens:
        vec[0] = 1.0
        return vec

    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "big") % dims
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign

    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]
