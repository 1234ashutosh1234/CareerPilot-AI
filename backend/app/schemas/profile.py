"""Pydantic schemas for viewing and editing the candidate profile."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.resume import (
    AchievementItemSchema,
    CertificationItemSchema,
    ContactDetailsSchema,
    EducationItemSchema,
    ExperienceItemSchema,
    ProjectItemSchema,
)


class CandidateProfileResponse(BaseModel):
    """Canonical candidate profile returned to the frontend."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    full_name: str | None = None
    contact_details: ContactDetailsSchema = Field(default_factory=ContactDetailsSchema)
    headline: str | None = None
    summary: str | None = None
    location: str | None = None
    remote_preference: str = "hybrid"
    work_authorization: str | None = None
    graduation_year: int | None = None
    cgpa: str | None = None
    target_roles: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    programming_languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    databases: list[str] = Field(default_factory=list)
    ai_ml_skills: list[str] = Field(default_factory=list)
    skill_provenance: dict[str, dict[str, str]] = Field(default_factory=dict)
    experience: list[ExperienceItemSchema] = Field(default_factory=list)
    internship_experience: list[ExperienceItemSchema] = Field(default_factory=list)
    projects: list[ProjectItemSchema] = Field(default_factory=list)
    education: list[EducationItemSchema] = Field(default_factory=list)
    certifications: list[CertificationItemSchema] = Field(default_factory=list)
    achievements: list[AchievementItemSchema] = Field(default_factory=list)
    links: dict[str, Any] = Field(default_factory=dict)
    desired_salary_min: int | None = None
    desired_salary_currency: str = "USD"
    updated_at: datetime

    @model_validator(mode="after")
    def _extract_skill_provenance_from_links(self) -> "CandidateProfileResponse":
        if "_skill_provenance" in self.links:
            links_copy = dict(self.links)
            raw_prov = links_copy.pop("_skill_provenance", None)
            self.links = links_copy
            if isinstance(raw_prov, dict) and not self.skill_provenance:
                cleaned: dict[str, dict[str, str]] = {}
                for cat, mapping in raw_prov.items():
                    if isinstance(mapping, dict):
                        cleaned[str(cat)] = {
                            str(k): str(v) for k, v in mapping.items() if v
                        }
                self.skill_provenance = cleaned
        return self


class CandidateProfileUpdateRequest(BaseModel):
    """Editable fields submitted from the Candidate Profile & Resume editors."""

    full_name: str | None = Field(default=None, max_length=200)
    contact_details: ContactDetailsSchema | None = None
    headline: str | None = Field(default=None, max_length=255)
    summary: str | None = None
    location: str | None = Field(default=None, max_length=200)
    remote_preference: str | None = Field(default=None, max_length=50)
    work_authorization: str | None = Field(default=None, max_length=120)
    graduation_year: int | None = Field(default=None, ge=1950, le=2040)
    cgpa: str | None = Field(default=None, max_length=32)
    target_roles: list[str] | None = None
    skills: list[str] | None = None
    programming_languages: list[str] | None = None
    frameworks: list[str] | None = None
    databases: list[str] | None = None
    ai_ml_skills: list[str] | None = None
    confirmed_skills: list[str] | dict[str, list[str]] | None = None
    skill_provenance: dict[str, dict[str, str]] | None = None
    experience: list[ExperienceItemSchema] | None = None
    internship_experience: list[ExperienceItemSchema] | None = None
    projects: list[ProjectItemSchema] | None = None
    education: list[EducationItemSchema] | None = None
    certifications: list[CertificationItemSchema] | None = None
    achievements: list[AchievementItemSchema] | None = None
    links: dict[str, Any] | None = None
    desired_salary_min: int | None = Field(default=None, ge=0)
    desired_salary_currency: str | None = Field(default=None, max_length=10)
