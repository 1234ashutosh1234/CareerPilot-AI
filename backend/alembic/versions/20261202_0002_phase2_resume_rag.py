"""Add Phase 2 resume versioning, structured profile fields, and resume_chunks pgvector table.

Revision ID: 0002_phase2_resume_rag
Revises: 0001_initial_schema
Create Date: 2026-12-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002_phase2_resume_rag"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def _embedding_type() -> sa.types.TypeEngine[object]:
    return Vector(384).with_variant(sa.JSON(), "sqlite")  # type: ignore[return-value]


def upgrade() -> None:
    # Resumes: version history and OCR/warning metadata
    op.add_column(
        "resumes",
        sa.Column("version_number", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column(
        "resumes",
        sa.Column("is_current", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.add_column(
        "resumes",
        sa.Column("parent_resume_id", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.add_column(
        "resumes",
        sa.Column("ocr_required", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "resumes",
        sa.Column("extraction_warnings", _json_type(), server_default="[]", nullable=False),
    )
    op.create_foreign_key(
        op.f("fk_resumes_parent_resume_id_resumes"),
        "resumes",
        "resumes",
        ["parent_resume_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # Candidate profiles: detailed Phase 2 structured fields
    op.add_column(
        "candidate_profiles", sa.Column("full_name", sa.String(length=200), nullable=True)
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("contact_details", _json_type(), server_default="{}", nullable=False),
    )
    op.add_column("candidate_profiles", sa.Column("graduation_year", sa.Integer(), nullable=True))
    op.add_column("candidate_profiles", sa.Column("cgpa", sa.String(length=32), nullable=True))
    op.add_column(
        "candidate_profiles",
        sa.Column("programming_languages", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("frameworks", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("databases", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("ai_ml_skills", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("internship_experience", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("projects", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("certifications", _json_type(), server_default="[]", nullable=False),
    )
    op.add_column(
        "candidate_profiles",
        sa.Column("achievements", _json_type(), server_default="[]", nullable=False),
    )

    # RAG resume chunks table
    op.create_table(
        "resume_chunks",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("resume_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("resume_version", sa.Integer(), nullable=False),
        sa.Column("section_name", sa.String(length=100), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("chunk_metadata", _json_type(), nullable=False),
        sa.Column("embedding", _embedding_type(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["resume_id"],
            ["resumes.id"],
            name=op.f("fk_resume_chunks_resume_id_resumes"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_resume_chunks_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_resume_chunks")),
    )
    op.create_index(
        op.f("ix_resume_chunks_resume_id"), "resume_chunks", ["resume_id"], unique=False
    )
    op.create_index(
        op.f("ix_resume_chunks_section_name"), "resume_chunks", ["section_name"], unique=False
    )
    op.create_index(op.f("ix_resume_chunks_user_id"), "resume_chunks", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_resume_chunks_user_id"), table_name="resume_chunks")
    op.drop_index(op.f("ix_resume_chunks_section_name"), table_name="resume_chunks")
    op.drop_index(op.f("ix_resume_chunks_resume_id"), table_name="resume_chunks")
    op.drop_table("resume_chunks")

    op.drop_column("candidate_profiles", "achievements")
    op.drop_column("candidate_profiles", "certifications")
    op.drop_column("candidate_profiles", "projects")
    op.drop_column("candidate_profiles", "internship_experience")
    op.drop_column("candidate_profiles", "ai_ml_skills")
    op.drop_column("candidate_profiles", "databases")
    op.drop_column("candidate_profiles", "frameworks")
    op.drop_column("candidate_profiles", "programming_languages")
    op.drop_column("candidate_profiles", "cgpa")
    op.drop_column("candidate_profiles", "graduation_year")
    op.drop_column("candidate_profiles", "contact_details")
    op.drop_column("candidate_profiles", "full_name")

    op.drop_constraint(op.f("fk_resumes_parent_resume_id_resumes"), "resumes", type_="foreignkey")
    op.drop_column("resumes", "extraction_warnings")
    op.drop_column("resumes", "ocr_required")
    op.drop_column("resumes", "parent_resume_id")
    op.drop_column("resumes", "is_current")
    op.drop_column("resumes", "version_number")
