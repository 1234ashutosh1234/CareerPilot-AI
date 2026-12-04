"""Semantic RAG retriever over pgvector resume chunks with source citations."""

import math
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.resume_chunk import ResumeChunk
from app.rag.embeddings import EmbeddingService
from app.schemas.resume import ResumeSearchHit


class ResumeRetriever:
    """User-scoped semantic retriever preserving resume version and section citations."""

    def __init__(
        self,
        session: AsyncSession,
        embedding_service: EmbeddingService | None = None,
    ) -> None:
        self._session = session
        self._embeddings = embedding_service or EmbeddingService()

    async def search(
        self,
        *,
        user_id: UUID,
        query: str,
        top_k: int = 5,
        resume_id: UUID | None = None,
    ) -> list[ResumeSearchHit]:
        """Retrieve top-k semantically similar chunks scoped strictly to user_id."""
        query_vector = await self._embeddings.embed_query(query)
        dialect_name = self._session.bind.dialect.name if self._session.bind else "sqlite"

        if dialect_name == "postgresql":
            distance_expr = ResumeChunk.embedding.cosine_distance(query_vector)
            stmt = (
                select(ResumeChunk, (1.0 - distance_expr).label("similarity"))
                .where(ResumeChunk.user_id == user_id)
                .order_by(distance_expr.asc())
                .limit(top_k)
            )
            if resume_id is not None:
                stmt = stmt.where(ResumeChunk.resume_id == resume_id)

            rows = (await self._session.execute(stmt)).all()
            return [
                ResumeSearchHit(
                    chunk_id=chunk.id,
                    resume_id=chunk.resume_id,
                    resume_version=chunk.resume_version,
                    section_name=chunk.section_name,
                    chunk_index=chunk.chunk_index,
                    content=chunk.content,
                    similarity_score=round(float(similarity), 4),
                    chunk_metadata=chunk.chunk_metadata,
                )
                for chunk, similarity in rows
            ]

        # Portable Python cosine fallback for SQLite test runs
        stmt_sqlite = select(ResumeChunk).where(ResumeChunk.user_id == user_id)
        if resume_id is not None:
            stmt_sqlite = stmt_sqlite.where(ResumeChunk.resume_id == resume_id)
        chunks = list((await self._session.execute(stmt_sqlite)).scalars().all())

        scored = [
            (chunk, _cosine_similarity(query_vector, list(chunk.embedding))) for chunk in chunks
        ]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return [
            ResumeSearchHit(
                chunk_id=chunk.id,
                resume_id=chunk.resume_id,
                resume_version=chunk.resume_version,
                section_name=chunk.section_name,
                chunk_index=chunk.chunk_index,
                content=chunk.content,
                similarity_score=round(score, 4),
                chunk_metadata=chunk.chunk_metadata,
            )
            for chunk, score in scored[:top_k]
        ]


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)
