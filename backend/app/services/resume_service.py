"""Resume upload, parsing, RAG indexing, versioning, and deletion service."""

from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.resume_intelligence import ResumeIntelligenceAgent
from app.core.exceptions import NotFoundError, ScannedPDFError
from app.core.logging import get_logger
from app.models.resume import Resume
from app.models.resume_chunk import ResumeChunk
from app.rag.chunker import chunk_resume_sections
from app.rag.embeddings import EmbeddingService
from app.repositories.profile_repository import ProfileRepository
from app.repositories.resume_repository import ResumeRepository
from app.repositories.user_repository import UserRepository
from app.schemas.resume import ExtractedResumeSchema
from app.services.resume_parser import validate_and_extract_resume
from app.services.storage_service import LocalResumeStorage
from app.utils import sanitize_filename

logger = get_logger(__name__)


class ResumeService:
    """Coordinates secure resume upload, structured extraction, profile sync, and RAG indexing."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        storage: LocalResumeStorage | None = None,
        agent: ResumeIntelligenceAgent | None = None,
        embeddings: EmbeddingService | None = None,
    ) -> None:
        self._session = session
        self._resumes = ResumeRepository(session)
        self._profiles = ProfileRepository(session)
        self._users = UserRepository(session)
        self._storage = storage or LocalResumeStorage()
        self._agent = agent or ResumeIntelligenceAgent()
        self._embeddings = embeddings or EmbeddingService()

    async def upload_and_process(
        self,
        *,
        user_id: UUID,
        filename: str,
        content_type: str | None,
        file_bytes: bytes,
        title: str | None = None,
        replace_resume_id: UUID | None = None,
    ) -> Resume:
        """Validate, store, parse, extract structured profile, and index into pgvector."""
        parsed_doc = validate_and_extract_resume(
            filename=filename,
            content_type=content_type,
            file_bytes=file_bytes,
        )

        extracted: ExtractedResumeSchema = await self._agent.extract(
            parsed_doc.sections, parsed_doc.raw_text
        )

        parent_id: UUID | None = None
        if replace_resume_id is not None:
            parent = await self._resumes.get_for_user(replace_resume_id, user_id)
            if parent is None:
                raise NotFoundError("Target resume to replace was not found")
            parent_id = parent.id
        else:
            current = await self._resumes.get_current_resume(user_id)
            if current is not None:
                parent_id = current.id

        version_number = await self._resumes.get_next_version_number(user_id)
        await self._resumes.mark_all_non_current(user_id)

        storage_key = self._storage.save_bytes(
            user_id=user_id,
            extension=parsed_doc.extension,
            data=file_bytes,
        )

        safe_filename = sanitize_filename(
            filename, fallback=f"resume{parsed_doc.extension}"
        )
        effective_title = (title or Path(safe_filename).stem or f"Resume v{version_number}")[:255]

        resume = Resume(
            user_id=user_id,
            title=effective_title,
            original_filename=safe_filename,
            storage_key=storage_key,
            mime_type=parsed_doc.mime_type,
            file_size_bytes=len(file_bytes),
            version_number=version_number,
            is_current=True,
            is_primary=True,
            parent_resume_id=parent_id,
            raw_text=parsed_doc.raw_text,
            parsed_data=extracted.model_dump(mode="json"),
            parse_status="completed",
            ocr_required=False,
            extraction_warnings=extracted.warnings,
        )
        try:
            await self._resumes.create_resume(resume)

            chunk_drafts = chunk_resume_sections(
                parsed_doc.sections,
                resume_id=resume.id,
                resume_version=version_number,
            )
            vectors = await self._embeddings.embed_texts([c.content for c in chunk_drafts])

            chunk_models = [
                ResumeChunk(
                    user_id=user_id,
                    resume_id=resume.id,
                    resume_version=version_number,
                    section_name=draft.section_name,
                    chunk_index=draft.chunk_index,
                    content=draft.content,
                    token_count=draft.token_count,
                    chunk_metadata=draft.chunk_metadata,
                    embedding=vec,
                )
                for draft, vec in zip(chunk_drafts, vectors, strict=True)
            ]
            if chunk_models:
                await self._resumes.add_chunks(chunk_models)

            await self._sync_profile_from_extraction(user_id=user_id, extracted=extracted)
            await self._users.log_activity(
                user_id=user_id,
                action="resume.upload",
                entity_type="resume",
                entity_id=str(resume.id),
                details={
                    "version_number": version_number,
                    "chunk_count": len(chunk_models),
                    "provider": extracted.extraction_provider,
                },
            )
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            self._storage.delete(storage_key)
            raise

        logger.info(
            "resume_processed",
            user_id=str(user_id),
            resume_id=str(resume.id),
            version_number=version_number,
            chunk_count=len(chunk_models),
        )
        loaded = await self._resumes.get_for_user(resume.id, user_id, include_chunks=True)
        assert loaded is not None
        return loaded

    async def list_resumes(self, user_id: UUID) -> list[Resume]:
        """Return all resume versions for a user."""
        return await self._resumes.list_for_user(user_id)

    async def get_resume(self, resume_id: UUID, user_id: UUID) -> Resume:
        """Return a single resume with its indexed chunk metadata."""
        resume = await self._resumes.get_for_user(resume_id, user_id, include_chunks=True)
        if resume is None:
            raise NotFoundError("Resume not found")
        return resume

    async def download_resume(self, resume_id: UUID, user_id: UUID) -> tuple[Resume, bytes]:
        """Fetch raw binary bytes for an authenticated user's own resume."""
        resume = await self._resumes.get_for_user(resume_id, user_id)
        if resume is None:
            raise NotFoundError("Resume not found")
        return resume, self._storage.read_bytes(resume.storage_key)

    async def delete_resume(self, resume_id: UUID, user_id: UUID) -> None:
        """Delete a resume version, its RAG chunks, and its private stored file."""
        resume = await self._resumes.get_for_user(resume_id, user_id)
        if resume is None:
            raise NotFoundError("Resume not found")

        was_current = resume.is_current
        storage_key = resume.storage_key
        await self._resumes.delete_resume(resume)

        if was_current:
            remaining = await self._resumes.list_for_user(user_id)
            if remaining:
                remaining[0].is_current = True
                remaining[0].is_primary = True

        await self._users.log_activity(
            user_id=user_id,
            action="resume.delete",
            entity_type="resume",
            entity_id=str(resume_id),
        )
        await self._session.commit()
        self._storage.delete(storage_key)

    async def _sync_profile_from_extraction(
        self, *, user_id: UUID, extracted: ExtractedResumeSchema
    ) -> None:
        profile = await self._profiles.get_or_create_for_user(user_id)

        if extracted.candidate_name:
            profile.full_name = extracted.candidate_name
        profile.contact_details = extracted.contact_details.model_dump(mode="json")
        if extracted.headline:
            profile.headline = extracted.headline
        if extracted.summary:
            profile.summary = extracted.summary
        if extracted.contact_details.location:
            profile.location = extracted.contact_details.location
        if extracted.graduation_year is not None:
            profile.graduation_year = extracted.graduation_year
        if extracted.cgpa is not None:
            profile.cgpa = extracted.cgpa

        profile.programming_languages = extracted.programming_languages
        profile.frameworks = extracted.frameworks
        profile.databases = extracted.databases
        profile.ai_ml_skills = extracted.ai_ml_skills

        merged_skills = list(
            dict.fromkeys(
                [
                    *extracted.programming_languages,
                    *extracted.frameworks,
                    *extracted.databases,
                    *extracted.ai_ml_skills,
                ]
            )
        )
        profile.skills = merged_skills

        profile.education = [item.model_dump(mode="json") for item in extracted.education]
        profile.internship_experience = [
            item.model_dump(mode="json") for item in extracted.internship_experience
        ]
        profile.experience = [item.model_dump(mode="json") for item in extracted.experience]
        profile.projects = [item.model_dump(mode="json") for item in extracted.projects]
        profile.certifications = [item.model_dump(mode="json") for item in extracted.certifications]
        profile.achievements = [item.model_dump(mode="json") for item in extracted.achievements]

        links = dict(profile.links or {})
        if extracted.contact_details.linkedin:
            links["linkedin"] = extracted.contact_details.linkedin
        if extracted.contact_details.github:
            links["github"] = extracted.contact_details.github
        if extracted.contact_details.portfolio:
            links["portfolio"] = extracted.contact_details.portfolio
        profile.links = links


__all__ = ["ResumeService", "ScannedPDFError"]
