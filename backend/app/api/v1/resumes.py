"""Resume upload, version management, secure download, and RAG search endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Response, UploadFile, status

from app.api.deps import CurrentUser, DBSession
from app.core.config import get_settings
from app.core.rate_limit import ResumeUploadRateLimit
from app.rag.retriever import ResumeRetriever
from app.schemas.common import MessageResponse
from app.schemas.resume import (
    ResumeDetailResponse,
    ResumeSearchRequest,
    ResumeSearchResponse,
    ResumeSummaryResponse,
)
from app.services.resume_parser import read_limited_upload
from app.services.resume_service import ResumeService
from app.utils import build_content_disposition

router = APIRouter(prefix="/resumes", tags=["Resumes"])


@router.post(
    "/upload",
    response_model=ResumeDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and parse a PDF/DOCX resume",
)
async def upload_resume(
    current_user: CurrentUser,
    db: DBSession,
    file: Annotated[UploadFile, File(...)],
    _: ResumeUploadRateLimit,
    title: Annotated[str | None, Form()] = None,
    replace_resume_id: Annotated[UUID | None, Form()] = None,
) -> ResumeDetailResponse:
    """Validate, extract structured JSON, index RAG chunks, and store a new resume version."""
    settings = get_settings()
    file_bytes = await read_limited_upload(
        file,
        max_bytes=settings.max_resume_size_bytes,
        max_size_mb=settings.max_resume_size_mb,
        declared_size=file.size,
    )
    resume = await ResumeService(db).upload_and_process(
        user_id=current_user.id,
        filename=file.filename or "resume",
        content_type=file.content_type,
        file_bytes=file_bytes,
        title=title,
        replace_resume_id=replace_resume_id,
    )
    return ResumeDetailResponse.model_validate(resume)


@router.get(
    "",
    response_model=list[ResumeSummaryResponse],
    summary="List resume version history",
)
async def list_resumes(
    current_user: CurrentUser,
    db: DBSession,
) -> list[ResumeSummaryResponse]:
    """Return all uploaded resume versions for the current user."""
    resumes = await ResumeService(db).list_resumes(current_user.id)
    return [ResumeSummaryResponse.model_validate(item) for item in resumes]


@router.get(
    "/{resume_id}",
    response_model=ResumeDetailResponse,
    summary="Get extracted details and chunks for a resume version",
)
async def get_resume(
    resume_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> ResumeDetailResponse:
    """Fetch a single resume version and its indexed RAG chunk citations."""
    resume = await ResumeService(db).get_resume(resume_id, current_user.id)
    return ResumeDetailResponse.model_validate(resume)


@router.get(
    "/{resume_id}/download",
    summary="Securely download original uploaded resume binary",
)
async def download_resume(
    resume_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> Response:
    """Download original resume file for the authenticated owner only."""
    resume, data = await ResumeService(db).download_resume(resume_id, current_user.id)
    return Response(
        content=data,
        media_type=resume.mime_type,
        headers={
            "Content-Disposition": build_content_disposition(resume.original_filename),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.delete(
    "/{resume_id}",
    response_model=MessageResponse,
    summary="Delete a resume version",
)
async def delete_resume(
    resume_id: UUID,
    current_user: CurrentUser,
    db: DBSession,
) -> MessageResponse:
    """Delete a resume version, its indexed chunks, and its stored file."""
    await ResumeService(db).delete_resume(resume_id, current_user.id)
    return MessageResponse(message="Resume deleted")


@router.post(
    "/search",
    response_model=ResumeSearchResponse,
    summary="Semantic RAG retrieval over candidate resume chunks",
)
async def search_resume_chunks(
    payload: ResumeSearchRequest,
    current_user: CurrentUser,
    db: DBSession,
) -> ResumeSearchResponse:
    """Search the authenticated user's resume chunks with source citations."""
    hits = await ResumeRetriever(db).search(
        user_id=current_user.id,
        query=payload.query,
        top_k=payload.top_k,
        resume_id=payload.resume_id,
    )
    return ResumeSearchResponse(query=payload.query, results=hits)
