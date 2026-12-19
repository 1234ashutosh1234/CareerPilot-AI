"""Section-aware resume chunking for grounded RAG citations."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.services.resume_parser import (
    ResumeSection,
    extract_project_title,
    split_project_blocks,
)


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
        if sec.canonical_name == "projects":
            for proj_idx, block in enumerate(split_project_blocks(sec.content)):
                project_title = extract_project_title(block[0])
                project_body = "\n".join(block).strip()
                extra_meta = {
                    "project_title": project_title,
                    "project_index": proj_idx,
                }
                pieces = (
                    [project_body]
                    if len(project_body) <= max_chars
                    else _split_long_text(project_body, max_chars=max_chars)
                )
                for piece_idx, piece in enumerate(pieces):
                    header = (
                        sec.original_heading
                        if piece_idx == 0
                        else f"{sec.original_heading} — {project_title}"
                    )
                    chunks.append(
                        _build_chunk(
                            section=sec,
                            chunk_index=chunk_idx,
                            body=piece,
                            resume_id=resume_id,
                            resume_version=resume_version,
                            heading_override=header,
                            extra_metadata=extra_meta,
                        )
                    )
                    chunk_idx += 1
            continue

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
    heading_override: str | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> ChunkDraft:
    heading = heading_override or section.original_heading
    formatted = f"[{heading}]\n{body}"
    token_count = max(1, len(formatted.split()))
    metadata: dict[str, Any] = {
        "resume_id": str(resume_id),
        "resume_version": resume_version,
        "section_name": section.canonical_name,
        "original_heading": section.original_heading,
    }
    if extra_metadata:
        metadata.update(extra_metadata)
    return ChunkDraft(
        section_name=section.canonical_name,
        chunk_index=chunk_index,
        content=formatted,
        token_count=token_count,
        chunk_metadata=metadata,
    )


def _wrap_long_line(line: str, max_chars: int) -> list[str]:
    if len(line) <= max_chars:
        return [line]
    segments: list[str] = []
    remaining = line.strip()
    while len(remaining) > max_chars:
        split_at = remaining.rfind(" ", 0, max_chars + 1)
        if split_at <= 0:
            split_at = max_chars
        part = remaining[:split_at].strip()
        if part:
            segments.append(part)
        remaining = remaining[split_at:].strip()
    if remaining:
        segments.append(remaining)
    return segments


def _split_long_text(text: str, *, max_chars: int) -> list[str]:
    pieces: list[str] = []
    current = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        for segment in _wrap_long_line(stripped, max_chars):
            candidate = f"{current}\n{segment}".strip() if current else segment
            if len(candidate) <= max_chars:
                current = candidate
            else:
                if current:
                    pieces.append(current)
                current = segment
    if current:
        pieces.append(current)
    return pieces
