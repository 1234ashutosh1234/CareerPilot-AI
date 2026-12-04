"""Document validation, PDF/DOCX text extraction, and section boundary preservation."""

import re
import zipfile
import zlib
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Protocol

import docx
import pymupdf

from app.core.config import get_settings
from app.core.exceptions import ScannedPDFError, UnsupportedFileError

PDF_MIME_TYPES = {"application/pdf", "application/x-pdf"}
DOCX_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/zip",
    "application/octet-stream",
}
MAX_DOCX_ZIP_ENTRIES = 1000
MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
DOCX_REQUIRED_ENTRIES = {"[Content_Types].xml", "word/document.xml"}
_ZIP_SCAN_CHUNK_BYTES = 64 * 1024


class SupportsAsyncRead(Protocol):
    """Minimal async upload stream interface for bounded reading."""

    async def read(self, size: int = -1, /) -> bytes: ...

SECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("summary", re.compile(r"^(summary|professional summary|profile|objective|about me)$", re.I)),
    ("education", re.compile(r"^(education|academic background|academics|qualifications)$", re.I)),
    (
        "skills",
        re.compile(
            r"^(skills|technical skills|core competencies|tech stack|technologies|tools)$",
            re.I,
        ),
    ),
    (
        "internships",
        re.compile(r"^(internships?|internship experience|industrial training)$", re.I),
    ),
    (
        "experience",
        re.compile(
            r"^(experience|work experience|professional experience|employment history)$",
            re.I,
        ),
    ),
    (
        "projects",
        re.compile(r"^(projects|personal projects|academic projects|key projects)$", re.I),
    ),
    (
        "certifications",
        re.compile(r"^(certifications?|licenses? & certifications?|courses?)$", re.I),
    ),
    (
        "achievements",
        re.compile(r"^(achievements?|awards?|honors?|accomplishments?|publications?)$", re.I),
    ),
]


@dataclass(frozen=True)
class ResumeSection:
    """Preserved section boundary extracted from a resume document."""

    canonical_name: str
    original_heading: str
    content: str


@dataclass(frozen=True)
class ParsedDocument:
    """Validated file metadata, full extracted text, and preserved sections."""

    extension: str
    mime_type: str
    raw_text: str
    sections: list[ResumeSection]


async def read_limited_upload(
    upload: SupportsAsyncRead,
    *,
    max_bytes: int,
    max_size_mb: int | None = None,
    declared_size: int | None = None,
    chunk_size: int = _ZIP_SCAN_CHUNK_BYTES,
) -> bytes:
    """Read an uploaded stream in chunks and abort before buffering oversized payloads."""
    limit_label = (
        f"{max_size_mb} MB" if max_size_mb is not None else f"{max_bytes} bytes"
    )
    if declared_size is not None and declared_size > max_bytes:
        raise UnsupportedFileError(f"Resume exceeds maximum allowed size of {limit_label}")

    chunks: list[bytes] = []
    total_read = 0
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > max_bytes:
            raise UnsupportedFileError(f"Resume exceeds maximum allowed size of {limit_label}")
        chunks.append(chunk)

    if total_read == 0:
        raise UnsupportedFileError("Uploaded resume file is empty")
    return b"".join(chunks)


def validate_and_extract_resume(
    *,
    filename: str,
    content_type: str | None,
    file_bytes: bytes,
) -> ParsedDocument:
    """Validate file extension, MIME type, magic bytes, and extract sectioned text."""
    settings = get_settings()
    if not file_bytes:
        raise UnsupportedFileError("Uploaded resume file is empty")
    if len(file_bytes) > settings.max_resume_size_bytes:
        raise UnsupportedFileError(
            f"Resume exceeds maximum allowed size of {settings.max_resume_size_mb} MB"
        )

    ext = Path(filename or "").suffix.lower()
    normalized_mime = (content_type or "").split(";")[0].strip().lower()

    if ext == ".pdf":
        if (
            normalized_mime
            and normalized_mime not in PDF_MIME_TYPES
            and normalized_mime != "application/octet-stream"
        ):
            raise UnsupportedFileError(f"Invalid MIME type for PDF: {normalized_mime}")
        if not file_bytes.lstrip().startswith(b"%PDF-"):
            raise UnsupportedFileError("File content does not match a valid PDF header")
        raw_text = _extract_pdf_text(file_bytes)
        effective_mime = "application/pdf"
    elif ext == ".docx":
        if normalized_mime and normalized_mime not in DOCX_MIME_TYPES:
            raise UnsupportedFileError(f"Invalid MIME type for DOCX: {normalized_mime}")
        if not file_bytes.startswith(b"PK\x03\x04"):
            raise UnsupportedFileError("File content does not match a valid DOCX archive")
        raw_text = _extract_docx_text(file_bytes)
        effective_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        raise UnsupportedFileError("Only .pdf and .docx resume files are supported")

    sections = split_into_sections(raw_text)
    return ParsedDocument(
        extension=ext,
        mime_type=effective_mime,
        raw_text=raw_text,
        sections=sections,
    )


def _extract_pdf_text(file_bytes: bytes) -> str:
    """Extract reading-order text from PDF and detect scanned/image-only PDFs."""
    try:
        open_pdf: Any = pymupdf.open
        doc: Any = open_pdf(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise UnsupportedFileError("Unable to open PDF document; file may be corrupted") from exc

    page_texts: list[str] = []
    image_count = 0
    page_count = len(doc)

    try:
        for page in doc:
            image_count += len(page.get_images(full=True))
            blocks = page.get_text("blocks")
            # Sort top-to-bottom, left-to-right to keep multi-block reading order predictable.
            text_blocks = sorted(
                (b for b in blocks if len(b) >= 5 and isinstance(b[4], str) and b[4].strip()),
                key=lambda b: (round(float(b[1]), 1), round(float(b[0]), 1)),
            )
            joined = "\n".join(str(b[4]).strip() for b in text_blocks)
            if joined:
                page_texts.append(joined)
    finally:
        doc.close()

    full_text = "\n\n".join(page_texts).strip()
    alnum_count = sum(ch.isalnum() for ch in full_text)

    if page_count > 0 and (alnum_count < 40 or (image_count > 0 and alnum_count < 80)):
        raise ScannedPDFError()

    if alnum_count == 0:
        raise UnsupportedFileError("No readable text found inside the uploaded PDF")

    return full_text


def _validate_docx_archive(file_bytes: bytes) -> None:
    """Inspect DOCX ZIP archive structure and enforce bounded decompression."""
    try:
        with zipfile.ZipFile(BytesIO(file_bytes)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_DOCX_ZIP_ENTRIES:
                raise UnsupportedFileError("DOCX archive contains too many entries")

            names = {info.filename for info in infos}
            if not DOCX_REQUIRED_ENTRIES.issubset(names):
                raise UnsupportedFileError("File content is not a valid DOCX document")

            declared_total = 0
            for info in infos:
                if info.file_size < 0 or info.compress_size < 0:
                    raise UnsupportedFileError("DOCX archive contains invalid entry metadata")
                declared_total += info.file_size
                if declared_total > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise UnsupportedFileError(
                        "DOCX archive exceeds safe uncompressed size limit"
                    )

            actual_total = 0
            for info in infos:
                if info.is_dir():
                    continue
                with archive.open(info, "r") as entry_stream:
                    while True:
                        chunk = entry_stream.read(_ZIP_SCAN_CHUNK_BYTES)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > MAX_DOCX_UNCOMPRESSED_BYTES:
                            raise UnsupportedFileError(
                                "DOCX archive exceeds safe uncompressed size limit"
                            )
    except UnsupportedFileError:
        raise
    except (zipfile.BadZipFile, RuntimeError, zlib.error, EOFError, OSError) as exc:
        raise UnsupportedFileError("Unable to open DOCX document; file may be corrupted") from exc


def _extract_docx_text(file_bytes: bytes) -> str:
    """Extract paragraphs and tables from DOCX while preserving order."""
    _validate_docx_archive(file_bytes)
    try:
        document = docx.Document(BytesIO(file_bytes))
    except Exception as exc:
        raise UnsupportedFileError("Unable to open DOCX document; file may be corrupted") from exc

    lines: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text:
            lines.append(text)

    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                lines.append(" | ".join(cells))

    full_text = "\n".join(lines).strip()
    if sum(ch.isalnum() for ch in full_text) < 10:
        raise UnsupportedFileError("No readable text found inside the uploaded DOCX")

    return full_text


def split_into_sections(raw_text: str) -> list[ResumeSection]:
    """Segment extracted resume text into canonical sections while preserving boundaries."""
    sections: list[ResumeSection] = []
    current_canonical = "header"
    current_heading = "Header & Contact"
    buffer: list[str] = []

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            if buffer and buffer[-1] != "":
                buffer.append("")
            continue

        matched_canonical = _match_section_heading(line)
        if matched_canonical is not None:
            content = "\n".join(buffer).strip()
            if content:
                sections.append(
                    ResumeSection(
                        canonical_name=current_canonical,
                        original_heading=current_heading,
                        content=content,
                    )
                )
            current_canonical = matched_canonical
            current_heading = line.rstrip(":").strip()
            buffer = []
        else:
            buffer.append(line)

    trailing = "\n".join(buffer).strip()
    if trailing:
        sections.append(
            ResumeSection(
                canonical_name=current_canonical,
                original_heading=current_heading,
                content=trailing,
            )
        )

    return sections


def _match_section_heading(line: str) -> str | None:
    candidate = line.strip().rstrip(":").strip()
    if not candidate or len(candidate) > 55 or len(candidate.split()) > 5:
        return None
    for canonical, pattern in SECTION_PATTERNS:
        if pattern.match(candidate):
            return canonical
    return None
