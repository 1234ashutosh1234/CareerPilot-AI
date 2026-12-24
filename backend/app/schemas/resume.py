"""Pydantic schemas for resume extraction, versioning, and RAG retrieval."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ContactDetailsSchema(BaseModel):
    """Structured contact information extracted from a resume."""

    email: str | None = None
    phone: str | None = None
    location: str | None = None
    linkedin: str | None = None
    github: str | None = None
    portfolio: str | None = None


class EducationItemSchema(BaseModel):
    """Structured education record with source evidence."""

    institution: str
    university: str | None = None
    degree: str | None = None
    field_of_study: str | None = None
    graduation_year: int | None = None
    cgpa: str | None = None
    location: str | None = None
    evidence_text: str | None = None
    source_section: str | None = None
    origin_key: str | None = None
    source_resume_id: str | None = None
    source_resume_version: int | None = None
    sync_source: str | None = None


class ExperienceItemSchema(BaseModel):
    """Structured internship or work experience record."""

    company: str
    role: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    location: str | None = None
    is_internship: bool = False
    employment_type: str | None = None
    description: str | None = None
    bullets: list[str] = Field(default_factory=list)
    evidence_text: str | None = None
    source_section: str | None = None
    origin_key: str | None = None
    source_resume_id: str | None = None
    source_resume_version: int | None = None
    sync_source: str | None = None


class ProjectItemSchema(BaseModel):
    """Structured technical project record."""

    name: str
    description: str | None = None
    technologies: list[str] = Field(default_factory=list)
    link: str | None = None
    dates: str | None = None
    bullets: list[str] = Field(default_factory=list)
    evidence_text: str | None = None
    source_section: str | None = None
    origin_key: str | None = None
    source_resume_id: str | None = None
    source_resume_version: int | None = None
    sync_source: str | None = None


class CertificationItemSchema(BaseModel):
    """Structured certification record."""

    name: str
    issuer: str | None = None
    year: str | None = None
    evidence_text: str | None = None
    source_section: str | None = None
    origin_key: str | None = None
    source_resume_id: str | None = None
    source_resume_version: int | None = None
    sync_source: str | None = None


class AchievementItemSchema(BaseModel):
    """Structured award or achievement record."""

    title: str
    description: str | None = None
    evidence_text: str | None = None
    source_section: str | None = None
    origin_key: str | None = None
    source_resume_id: str | None = None
    source_resume_version: int | None = None
    sync_source: str | None = None


class LeadershipItemSchema(BaseModel):
    """Structured leadership or position-of-responsibility record."""

    role: str
    organization: str | None = None
    dates: str | None = None
    description: str | None = None
    bullets: list[str] = Field(default_factory=list)
    evidence_text: str | None = None
    source_section: str | None = None


class ExtractedResumeSchema(BaseModel):
    """Validated JSON schema for resume intelligence extraction."""

    candidate_name: str | None = None
    contact_details: ContactDetailsSchema = Field(default_factory=ContactDetailsSchema)
    headline: str | None = None
    summary: str | None = None
    education: list[EducationItemSchema] = Field(default_factory=list)
    graduation_year: int | None = None
    cgpa: str | None = None
    programming_languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    databases: list[str] = Field(default_factory=list)
    ai_ml_skills: list[str] = Field(default_factory=list)
    internship_experience: list[ExperienceItemSchema] = Field(default_factory=list)
    experience: list[ExperienceItemSchema] = Field(default_factory=list)
    projects: list[ProjectItemSchema] = Field(default_factory=list)
    certifications: list[CertificationItemSchema] = Field(default_factory=list)
    achievements: list[AchievementItemSchema] = Field(default_factory=list)
    leadership: list[LeadershipItemSchema] = Field(default_factory=list)
    extraction_provider: str = "heuristic"
    warnings: list[str] = Field(default_factory=list)


class ResumeChunkSummary(BaseModel):
    """Summary of an indexed RAG chunk without exposing unnecessary storage internals."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    resume_id: UUID
    resume_version: int
    section_name: str
    chunk_index: int
    content: str
    token_count: int
    chunk_metadata: dict[str, Any] = Field(default_factory=dict)


class ResumeSummaryResponse(BaseModel):
    """Resume list item with version metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    original_filename: str
    mime_type: str
    file_size_bytes: int
    version_number: int
    is_current: bool
    is_primary: bool
    parent_resume_id: UUID | None
    parse_status: str
    ocr_required: bool
    extraction_warnings: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ResumeDetailResponse(ResumeSummaryResponse):
    """Detailed resume view including parsed JSON and indexed chunk citations."""

    parsed_data: ExtractedResumeSchema | None = None
    chunks: list[ResumeChunkSummary] = Field(default_factory=list)


class ResumeSearchRequest(BaseModel):
    """Semantic search query over the current user's resume chunks."""

    query: str = Field(min_length=2, max_length=500)
    top_k: int = Field(default=5, ge=1, le=20)
    resume_id: UUID | None = None


class ResumeSearchHit(BaseModel):
    """Single semantic retrieval hit with source citation metadata."""

    chunk_id: UUID
    resume_id: UUID
    resume_version: int
    section_name: str
    chunk_index: int
    content: str
    similarity_score: float
    chunk_metadata: dict[str, Any] = Field(default_factory=dict)


class ResumeSearchResponse(BaseModel):
    """Semantic retrieval response."""

    query: str
    results: list[ResumeSearchHit]
