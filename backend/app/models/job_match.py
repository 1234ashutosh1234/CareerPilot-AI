"""Candidate-to-job match scorecard ORM model."""

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Boolean, Float, ForeignKey, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.job import Job
    from app.models.user import User


class JobMatch(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Explainable compatibility score between a candidate and a job posting."""

    __tablename__ = "job_matches"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_job_matches_user_job"),)

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    overall_score: Mapped[float] = mapped_column(Float, nullable=False)
    semantic_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    skill_overlap_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    constraint_passed: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    matched_skills: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    missing_skills: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="new", nullable=False)

    user: Mapped["User"] = relationship(back_populates="job_matches")
    job: Mapped["Job"] = relationship(back_populates="matches")
