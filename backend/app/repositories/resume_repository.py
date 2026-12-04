"""Repository for versioned resume documents and RAG chunks."""

from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.resume import Resume
from app.models.resume_chunk import ResumeChunk


class ResumeRepository:
    """User-scoped persistence for resumes and indexed chunks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_for_user(self, user_id: UUID) -> list[Resume]:
        """List all resume versions belonging to a user, newest first."""
        stmt = (
            select(Resume)
            .where(Resume.user_id == user_id)
            .order_by(Resume.version_number.desc(), Resume.created_at.desc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def get_for_user(
        self, resume_id: UUID, user_id: UUID, *, include_chunks: bool = False
    ) -> Resume | None:
        """Fetch a single resume owned by user_id."""
        stmt = select(Resume).where(Resume.id == resume_id, Resume.user_id == user_id)
        if include_chunks:
            stmt = stmt.options(selectinload(Resume.chunks))
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_next_version_number(self, user_id: UUID) -> int:
        """Return next sequential version number for the user's resumes."""
        stmt = select(func.max(Resume.version_number)).where(Resume.user_id == user_id)
        current_max = (await self._session.execute(stmt)).scalar_one_or_none()
        return int(current_max or 0) + 1

    async def get_current_resume(self, user_id: UUID) -> Resume | None:
        """Fetch the currently active resume version for user_id."""
        stmt = (
            select(Resume)
            .where(Resume.user_id == user_id, Resume.is_current.is_(True))
            .order_by(Resume.version_number.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def mark_all_non_current(self, user_id: UUID) -> None:
        """Demote existing current resumes before promoting a new version."""
        stmt = (
            update(Resume)
            .where(Resume.user_id == user_id, Resume.is_current.is_(True))
            .values(is_current=False, is_primary=False)
        )
        await self._session.execute(stmt)

    async def create_resume(self, resume: Resume) -> Resume:
        """Insert a new resume row and flush to obtain its ID."""
        self._session.add(resume)
        await self._session.flush()
        return resume

    async def add_chunks(self, chunks: list[ResumeChunk]) -> None:
        """Bulk insert indexed resume chunks."""
        self._session.add_all(chunks)
        await self._session.flush()

    async def delete_resume(self, resume: Resume) -> None:
        """Delete a resume and its cascaded chunks."""
        await self._session.delete(resume)
        await self._session.flush()
