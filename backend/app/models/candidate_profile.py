"""Canonical candidate profile ORM model."""

from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User


class CandidateProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Structured career profile and search preferences for a user."""

    __tablename__ = "candidate_profiles"

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    contact_details: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    headline: Mapped[str | None] = mapped_column(String(255), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    location: Mapped[str | None] = mapped_column(String(200), nullable=True)
    remote_preference: Mapped[str] = mapped_column(String(50), default="hybrid", nullable=False)
    work_authorization: Mapped[str | None] = mapped_column(String(120), nullable=True)
    graduation_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cgpa: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_roles: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    skills: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    programming_languages: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    frameworks: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    databases: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    ai_ml_skills: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    experience: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    internship_experience: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, default=list, nullable=False
    )
    projects: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    education: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list, nullable=False)
    certifications: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, default=list, nullable=False
    )
    achievements: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONType, default=list, nullable=False
    )
    links: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    desired_salary_min: Mapped[int | None] = mapped_column(Integer, nullable=True)
    desired_salary_currency: Mapped[str] = mapped_column(String(10), default="USD", nullable=False)

    user: Mapped["User"] = relationship(back_populates="profile")
