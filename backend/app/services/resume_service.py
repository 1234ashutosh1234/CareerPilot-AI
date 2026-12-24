"""Resume upload, parsing, RAG indexing, versioning, and deletion service."""

from pathlib import Path
from typing import Any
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
from app.services.profile_provenance import (
    canon_company_text,
    canon_degree_text,
    canon_origin_text,
    classify_record_provenance,
    compute_origin_key,
    is_protected_profile_record,
    matches_override_item,
    normalize_date_for_match,
    origin_name_similarity,
    records_match_for_reconciliation,
)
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

            await self._sync_profile_from_extraction(
                user_id=user_id,
                extracted=extracted,
                source_resume_id=str(resume.id),
                source_resume_version=version_number,
            )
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

    _SKILL_CATEGORIES: tuple[str, ...] = (
        "programming_languages",
        "frameworks",
        "databases",
        "ai_ml_skills",
    )

    @staticmethod
    def _normalize_date_for_match(raw_value: object) -> str:
        return normalize_date_for_match(raw_value)

    @staticmethod
    def _classify_record_provenance(item: dict[str, Any]) -> str:
        return classify_record_provenance(item)

    @staticmethod
    def _is_manual_or_unknown_record(item: dict[str, Any]) -> bool:
        return is_protected_profile_record(item)

    @staticmethod
    def _canon_origin_text(val: object) -> str:
        return canon_origin_text(val)

    @staticmethod
    def _canon_company_text(val: object) -> str:
        return canon_company_text(val)

    @staticmethod
    def _canon_degree_text(val: object) -> str:
        return canon_degree_text(val)

    @staticmethod
    def _compute_origin_key(section_kind: str, item: dict[str, Any]) -> str:
        return compute_origin_key(section_kind, item)

    @staticmethod
    def _origin_name_similarity(left: str, right: str) -> float:
        return origin_name_similarity(left, right)

    @staticmethod
    def _reconcile_skill_list(
        existing: list[str] | None,
        incoming: list[str],
        prior_resume_skills: set[str],
        *,
        existing_prov: dict[str, str] | None = None,
        has_tracked_prov: bool = False,
    ) -> tuple[list[str], dict[str, str]]:
        """Reconcile skill list using durable provenance while keeping manual/unknown skills."""
        prov_map = dict(existing_prov or {})
        incoming_clean: list[str] = []
        incoming_lower: set[str] = set()
        for value in incoming:
            clean = str(value or "").strip()
            if not clean:
                continue
            low = clean.lower()
            if low not in incoming_lower:
                incoming_lower.add(low)
                incoming_clean.append(clean)

        result: list[str] = []
        next_prov: dict[str, str] = {}
        seen: set[str] = set()

        for value in existing or []:
            clean = str(value or "").strip()
            if not clean:
                continue
            low = clean.lower()
            if low in seen:
                continue
            state = prov_map.get(low)
            if low in incoming_lower:
                seen.add(low)
                result.append(clean)
                if state in {"manual", "user_confirmed"}:
                    next_prov[low] = state
                elif state == "resume":
                    next_prov[low] = "resume"
            elif state in {"manual", "user_confirmed"}:
                seen.add(low)
                result.append(clean)
                next_prov[low] = state
            elif state == "resume" or (not has_tracked_prov and low in prior_resume_skills):
                continue
            else:
                seen.add(low)
                result.append(clean)

        for clean in incoming_clean:
            low = clean.lower()
            if low not in seen:
                seen.add(low)
                result.append(clean)
                next_prov[low] = "resume"
        return result, next_prov

    @staticmethod
    def _matches_override_item(
        existing_item: dict[str, Any],
        inc_item: dict[str, Any],
        *,
        section_kind: str = "",
    ) -> bool:
        inferred_kind = section_kind or str(existing_item.get("origin_key") or "").split("|", 1)[0]
        return matches_override_item(inferred_kind, existing_item, inc_item)

    @classmethod
    def _reconcile_section_items(
        cls,
        existing: list[dict[str, Any]] | None,
        incoming: list[dict[str, Any]],
        *,
        section_kind: str = "",
    ) -> list[dict[str, Any]]:
        """Reconcile incoming resume records against existing profile items non-destructively."""
        protected_items = [
            dict(item)
            for item in (existing or [])
            if is_protected_profile_record(item)
        ]

        # Deduplicate incoming items first (supporting missing start date -> known start date).
        deduped_incoming: list[dict[str, Any]] = []
        for raw_item in incoming:
            item = dict(raw_item)
            matched_idx: int | None = None
            for idx, prev in enumerate(deduped_incoming):
                if records_match_for_reconciliation(section_kind, prev, item):
                    matched_idx = idx
                    break
            if matched_idx is not None:
                prev_start = normalize_date_for_match(
                    deduped_incoming[matched_idx].get("start_date")
                )
                cur_start = normalize_date_for_match(item.get("start_date"))
                if cur_start and not prev_start:
                    deduped_incoming[matched_idx] = item
            else:
                deduped_incoming.append(item)

        if not deduped_incoming:
            return protected_items

        reconciled: list[dict[str, Any]] = list(protected_items)
        for inc_item in deduped_incoming:
            match_idx: int | None = None
            for idx, existing_item in enumerate(reconciled):
                if matches_override_item(section_kind, existing_item, inc_item):
                    match_idx = idx
                    break
                if records_match_for_reconciliation(section_kind, existing_item, inc_item):
                    match_idx = idx
                    break
            if match_idx is not None:
                cur = dict(reconciled[match_idx])
                if is_protected_profile_record(cur):
                    # Preserve manual, manual_override, and unknown-origin fields; never overwrite
                    # existing bullets, descriptions, links, or unknown provenance state.
                    for field, val in inc_item.items():
                        if field in {
                            "sync_source",
                            "origin_key",
                            "source_resume_id",
                            "source_resume_version",
                            "evidence_text",
                            "source_section",
                        }:
                            continue
                        if not cur.get(field) and val:
                            cur[field] = val
                    reconciled[match_idx] = cur
                else:
                    reconciled[match_idx] = inc_item
            else:
                reconciled.append(inc_item)
        return reconciled

    async def _sync_profile_from_extraction(
        self,
        *,
        user_id: UUID,
        extracted: ExtractedResumeSchema,
        source_resume_id: str | None = None,
        source_resume_version: int | None = None,
    ) -> None:
        profile = await self._profiles.get_or_create_for_user(user_id)

        if extracted.candidate_name:
            profile.full_name = extracted.candidate_name

        existing_contact = dict(profile.contact_details or {})
        incoming_contact = extracted.contact_details.model_dump(mode="json")
        for field, value in incoming_contact.items():
            if value:
                existing_contact[field] = value
        profile.contact_details = existing_contact

        if extracted.headline:
            profile.headline = extracted.headline
        if extracted.summary:
            profile.summary = extracted.summary
        if extracted.contact_details.location:
            profile.location = extracted.contact_details.location
        elif existing_contact.get("location") and not profile.location:
            profile.location = str(existing_contact["location"])
        if extracted.graduation_year is not None:
            profile.graduation_year = extracted.graduation_year
        if extracted.cgpa is not None:
            profile.cgpa = extracted.cgpa

        prior_resumes = [
            r
            for r in await self._resumes.list_for_user(user_id)
            if str(r.id) != str(source_resume_id)
        ]

        def _prior_skill_set(field: str) -> set[str]:
            found: set[str] = set()
            for res in prior_resumes:
                pdata = res.parsed_data if isinstance(res.parsed_data, dict) else {}
                for val in pdata.get(field) or []:
                    clean = str(val or "").strip().lower()
                    if clean:
                        found.add(clean)
            return found

        existing_links = dict(profile.links or {})
        raw_prov = existing_links.get("_skill_provenance")
        skill_prov: dict[str, dict[str, str]] = (
            {
                str(cat): {str(k).strip().lower(): str(v) for k, v in mapping.items()}
                for cat, mapping in raw_prov.items()
                if isinstance(mapping, dict)
            }
            if isinstance(raw_prov, dict)
            else {}
        )
        has_tracked_prov = any(
            bool(skill_prov.get(cat)) for cat in (*self._SKILL_CATEGORIES, "skills")
        )

        prior_langs = _prior_skill_set("programming_languages")
        prior_frameworks = _prior_skill_set("frameworks")
        prior_databases = _prior_skill_set("databases")
        prior_ai_ml = _prior_skill_set("ai_ml_skills")
        prior_all_skills = prior_langs | prior_frameworks | prior_databases | prior_ai_ml

        profile.programming_languages, next_langs_prov = self._reconcile_skill_list(
            profile.programming_languages,
            extracted.programming_languages,
            prior_langs,
            existing_prov=skill_prov.get("programming_languages"),
            has_tracked_prov=has_tracked_prov,
        )
        profile.frameworks, next_fw_prov = self._reconcile_skill_list(
            profile.frameworks,
            extracted.frameworks,
            prior_frameworks,
            existing_prov=skill_prov.get("frameworks"),
            has_tracked_prov=has_tracked_prov,
        )
        profile.databases, next_db_prov = self._reconcile_skill_list(
            profile.databases,
            extracted.databases,
            prior_databases,
            existing_prov=skill_prov.get("databases"),
            has_tracked_prov=has_tracked_prov,
        )
        profile.ai_ml_skills, next_ai_prov = self._reconcile_skill_list(
            profile.ai_ml_skills,
            extracted.ai_ml_skills,
            prior_ai_ml,
            existing_prov=skill_prov.get("ai_ml_skills"),
            has_tracked_prov=has_tracked_prov,
        )
        reconciled_cat_union = [
            *profile.programming_languages,
            *profile.frameworks,
            *profile.databases,
            *profile.ai_ml_skills,
        ]
        cat_prov_union: dict[str, str] = {}
        for sub_map in (next_langs_prov, next_fw_prov, next_db_prov, next_ai_prov):
            for k, v in sub_map.items():
                if v in {"manual", "user_confirmed"} or k not in cat_prov_union:
                    cat_prov_union[k] = v
        merged_flat_prov = dict(skill_prov.get("skills", {}))
        for k, v in cat_prov_union.items():
            if merged_flat_prov.get(k) not in {"manual", "user_confirmed"}:
                merged_flat_prov[k] = v

        profile.skills, next_flat_prov = self._reconcile_skill_list(
            profile.skills,
            reconciled_cat_union,
            prior_all_skills,
            existing_prov=merged_flat_prov,
            has_tracked_prov=has_tracked_prov,
        )
        skill_prov["programming_languages"] = next_langs_prov
        skill_prov["frameworks"] = next_fw_prov
        skill_prov["databases"] = next_db_prov
        skill_prov["ai_ml_skills"] = next_ai_prov
        skill_prov["skills"] = next_flat_prov

        def _stamp(section_kind: str, items: list[Any]) -> list[dict[str, Any]]:
            stamped: list[dict[str, Any]] = []
            for item in items:
                dumped = item.model_dump(mode="json")
                dumped["sync_source"] = "resume"
                if not dumped.get("origin_key"):
                    dumped["origin_key"] = self._compute_origin_key(section_kind, dumped)
                if source_resume_id is not None:
                    dumped["source_resume_id"] = source_resume_id
                if source_resume_version is not None:
                    dumped["source_resume_version"] = source_resume_version
                stamped.append(dumped)
            return stamped

        profile.education = self._reconcile_section_items(
            profile.education,
            _stamp("edu", extracted.education),
            section_kind="edu",
        )
        profile.internship_experience = self._reconcile_section_items(
            profile.internship_experience,
            _stamp("exp", extracted.internship_experience),
            section_kind="exp",
        )
        profile.experience = self._reconcile_section_items(
            profile.experience,
            _stamp("exp", extracted.experience),
            section_kind="exp",
        )
        profile.projects = self._reconcile_section_items(
            profile.projects,
            _stamp("proj", extracted.projects),
            section_kind="proj",
        )
        profile.certifications = self._reconcile_section_items(
            profile.certifications,
            _stamp("cert", extracted.certifications),
            section_kind="cert",
        )
        profile.achievements = self._reconcile_section_items(
            profile.achievements,
            _stamp("ach", extracted.achievements),
            section_kind="ach",
        )

        links = dict(profile.links or {})
        links["_skill_provenance"] = skill_prov
        if extracted.contact_details.linkedin:
            links["linkedin"] = extracted.contact_details.linkedin
        if extracted.contact_details.github:
            links["github"] = extracted.contact_details.github
        if extracted.contact_details.portfolio:
            links["portfolio"] = extracted.contact_details.portfolio
        profile.links = links


__all__ = ["ResumeService", "ScannedPDFError"]
