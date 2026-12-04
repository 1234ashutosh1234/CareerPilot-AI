"""Section-aware resume chunking for grounded RAG citations."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.services.resume_parser import ResumeSection


@dataclass(frozen=True)
class ChunkDraft:
    """Chunk ready for embedding generation and pgvector storage."""

    section_name: str
    chunk_index: int
    content: str
    token_count: int
    chunk_metadata: dict[str, Any]


def chunk_resume_sections(
    sections: list[ResumeSection],
    *,
    resume_id: UUID,
    resume_version: int,
    max_chars: int = 550,
) -> list[ChunkDraft]:
    """Split resume sections into semantic chunks while preserving section boundaries."""
    chunks: list[ChunkDraft] = []
    chunk_idx = 0

    for sec in sections:
        paragraphs = [p.strip() for p in sec.content.split("\n\n") if p.strip()]
        if not paragraphs:
            paragraphs = [sec.content.strip()]

        buffer = ""
        for para in paragraphs:
            candidate = f"{buffer}\n{para}".strip() if buffer else para
            if len(candidate) <= max_chars:
                buffer = candidate
                continue

            if buffer:
                chunks.append(
                    _build_chunk(
                        section=sec,
                        chunk_index=chunk_idx,
                        body=buffer,
                        resume_id=resume_id,
                        resume_version=resume_version,
                    )
                )
                chunk_idx += 1
                buffer = ""

            if len(para) <= max_chars:
                buffer = para
            else:
                # Split oversized paragraphs along line boundaries first.
                for piece in _split_long_text(para, max_chars=max_chars):
                    chunks.append(
                        _build_chunk(
                            section=sec,
                            chunk_index=chunk_idx,
                            body=piece,
                            resume_id=resume_id,
                            resume_version=resume_version,
                        )
                    )
                    chunk_idx += 1

        if buffer:
            chunks.append(
                _build_chunk(
                    section=sec,
                    chunk_index=chunk_idx,
                    body=buffer,
                    resume_id=resume_id,
                    resume_version=resume_version,
                )
            )
            chunk_idx += 1

    return chunks


def _build_chunk(
    *,
    section: ResumeSection,
    chunk_index: int,
    body: str,
    resume_id: UUID,
    resume_version: int,
) -> ChunkDraft:
    formatted = f"[{section.original_heading}]\n{body}"
    token_count = max(1, len(formatted.split()))
    return ChunkDraft(
        section_name=section.canonical_name,
        chunk_index=chunk_index,
        content=formatted,
        token_count=token_count,
        chunk_metadata={
            "resume_id": str(resume_id),
            "resume_version": resume_version,
            "section_name": section.canonical_name,
            "original_heading": section.original_heading,
        },
    )


def _split_long_text(text: str, *, max_chars: int) -> list[str]:
    pieces: list[str] = []
    current = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        candidate = f"{current}\n{stripped}".strip() if current else stripped
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                pieces.append(current)
            current = stripped[:max_chars]
    if current:
        pieces.append(current)
    return pieces
