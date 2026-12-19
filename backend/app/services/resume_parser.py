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
    (
        "summary",
        re.compile(
            r"^(?:summary|professional\s+summary|career\s+summary|executive\s+summary|"
            r"profile|objective|career\s+objective|about\s+me)$",
            re.I,
        ),
    ),
    (
        "education",
        re.compile(
            r"^(?:education|academic\s+details|academic\s+background|academics|"
            r"academic\s+qualifications?|educational\s+qualifications?|qualifications?|"
            r"education\s*(?:&|and)\s*academic\s+details)$",
            re.I,
        ),
    ),
    (
        "skills",
        re.compile(
            r"^(?:skills|technical\s+skills|core\s+competencies|tech\s+stack|technologies|tools|"
            r"skills\s*(?:&|and)\s*technologies)$",
            re.I,
        ),
    ),
    (
        "internships",
        re.compile(
            r"^(?:internships?|internship\s+experience|summer\s+internships?|industrial\s+training)$",
            re.I,
        ),
    ),
    (
        "experience",
        re.compile(
            r"^(?:experience|work\s+experience|professional\s+experience|employment\s+history|"
            r"work\s+history|career\s+history)$",
            re.I,
        ),
    ),
    (
        "projects",
        re.compile(
            r"^(?:projects|personal\s+projects|academic\s+projects|key\s+projects|"
            r"technical\s+projects|selected\s+projects|notable\s+projects)$",
            re.I,
        ),
    ),
    (
        "certifications",
        re.compile(
            r"^(?:certifications?|certificates?|courses?|"
            r"licenses?\s*(?:&|and)\s*certifications?|"
            r"certifications?\s*(?:&|and)\s*licenses?|"
            r"training\s*(?:&|and)\s*certifications?)$",
            re.I,
        ),
    ),
    (
        "achievements",
        re.compile(
            r"^(?:achievements?|awards?|honors?|honours?|accomplishments?|publications?|"
            r"awards?\s*(?:&|and)\s*achievements?|achievements?\s*(?:&|and)\s*awards?|"
            r"honors?\s*(?:&|and)\s*awards?|honours?\s*(?:&|and)\s*awards?)$",
            re.I,
        ),
    ),
    (
        "leadership",
        re.compile(
            r"^(?:leadership|leadership\s+experience|positions?\s+of\s+responsibility|"
            r"roles?\s*(?:&|and)\s*responsibilities?|extracurricular(?:\s+activities)?|"
            r"co-curricular(?:\s+activities)?|volunteering|volunteer\s+experience)$",
            re.I,
        ),
    ),
]

_HEADING_SPLIT_RE = re.compile(r"\s*(?:,|&|/|\||\band\b)\s*", re.I)
_BULLET_PREFIX_RE = re.compile(r"^\s*[•●▪◦\-*–—]\s+")
_CERTIFICATION_STRONG_RE = re.compile(
    r"\b(?:certified|certifications?|certificates?|credentials?|licenses?|licensed|"
    r"specialization|specialisation|nanodegree|bootcamp|course\s+completion|"
    r"completed\s+(?:the\s+)?course|verified\s+certificate|issued\s+by|"
    r"credential\s+id|badge)\b",
    re.I,
)
_CERTIFICATION_TRAINING_RE = re.compile(
    r"\b(?:(?:core|technical|vocational|corporate)\s+)?training\b",
    re.I,
)
_CERTIFICATION_PLATFORM_RE = re.compile(
    r"\b(?:coursera|udemy|edx|deeplearning\.ai|nptel|udacity|pluralsight|"
    r"datacamp|linkedin\s+learning|microsoft\s+learn|aws\s+academy|aws\s+certified|"
    r"google\s+cloud|azure\s+fundamentals|oracle\s+certified|cisco\s+certified|"
    r"comptia|freecodecamp)\b",
    re.I,
)
_ACHIEVEMENT_SIGNAL_RE = re.compile(
    r"\b(?:winner|1st\s+place|2nd\s+place|3rd\s+place|first\s+place|second\s+place|"
    r"third\s+place|runner[\s-]+up|finalist|semi[\s-]?finalist|hackathon|awards?|"
    r"awarded|prize|medal|gold\s+medal|silver\s+medal|bronze\s+medal|"
    r"scholarship|fellowship|merit\s+(?:certificate|list|award)|dean'?s\s+list|"
    r"top\s+\d+%?|ranked\s+#?\d+|rank\s+#?\d+|shortlisted|percentile|"
    r"publications?|published|research\s+paper|patent|honors?|honours?|"
    r"distinction|champion|best\s+paper|best\s+project)\b",
    re.I,
)
_LEADERSHIP_STRONG_RE = re.compile(
    r"\b(?:president|vice\s+president|chair|chairperson|co[\s-]+chair|"
    r"(?:technical|team|student|project|chapter|club|event)\s+lead|co[\s-]+lead|"
    r"captain|head\s+of|coordinator|convener|secretary|treasurer|ambassador|"
    r"executive\s+member|club|society|chapter|council|student\s+body|committee)\b",
    re.I,
)
_LEADERSHIP_SIGNAL_RE = re.compile(
    r"\b(?:president|vice\s+president|chair|chairperson|co[\s-]+chair|"
    r"(?:technical|team|student|project|chapter|club|event)\s+lead|co[\s-]+lead|"
    r"captain|head\s+of|coordinator|organizer|organiser|convener|secretary|"
    r"treasurer|mentor|mentored|ambassador|representative|executive\s+member|"
    r"committee|club|society|chapter|council|student\s+body|volunteer|"
    r"founded|co[\s-]+founded|organized|organised|led\s+(?:a\s+|the\s+)?(?:team|club|technical))\b",
    re.I,
)
_INTERNSHIP_COMBINED_RE = re.compile(
    r"\b(?:intern|internship|summer\s+intern|software\s+intern|backend\s+intern|"
    r"frontend\s+intern|data\s+intern|trainee|industrial\s+training)\b",
    re.I,
)
_EXPERIENCE_ROLE_RE = re.compile(
    r"\b(?:engineer|developer|analyst|consultant|architect|scientist|manager)\b",
    re.I,
)
_PROJECT_COMBINED_STRONG_RE = re.compile(
    r"(?:\b(?:tech(?:nologies)?(?:\s+stack|\s+used)?|stack|tools?|built\s+with)\s*:|"
    r"https?://(?:www\.)?(?:github|gitlab|bitbucket)\.\w+/)",
    re.I,
)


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
    current_categories: list[str] = ["header"]
    current_heading = "Header & Contact"
    buffer: list[str] = []

    def _flush_current() -> None:
        content = "\n".join(buffer).strip()
        if not content:
            return
        if len(current_categories) == 1:
            sections.append(
                ResumeSection(
                    canonical_name=current_categories[0],
                    original_heading=current_heading,
                    content=content,
                )
            )
            return
        sections.extend(
            _split_combined_section(
                original_heading=current_heading,
                categories=current_categories,
                lines=buffer,
            )
        )

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            if buffer and buffer[-1] != "":
                buffer.append("")
            continue

        matched_categories = _match_section_heading(line)
        if matched_categories is not None:
            _flush_current()
            current_categories = matched_categories
            current_heading = _clean_heading_text(line)
            buffer = []
        else:
            buffer.append(line)

    _flush_current()
    return sections


def _clean_heading_text(line: str) -> str:
    return line.strip().lstrip("#*").rstrip(":").rstrip("*").strip()


def _match_single_section(candidate: str) -> str | None:
    if not candidate or len(candidate) > 65 or len(candidate.split()) > 6:
        return None
    for canonical, pattern in SECTION_PATTERNS:
        if pattern.match(candidate):
            return canonical
    return None


def _match_section_heading(line: str) -> list[str] | None:
    stripped = line.strip()
    if not stripped or _BULLET_PREFIX_RE.match(stripped) or stripped.endswith("."):
        return None
    if "@" in stripped or "http" in stripped.lower():
        return None

    candidate = _clean_heading_text(stripped)
    if not candidate or len(candidate) > 95 or len(candidate.split()) > 10:
        return None

    single = _match_single_section(candidate)
    if single is not None:
        return [single]

    parts = [part.strip() for part in _HEADING_SPLIT_RE.split(candidate) if part.strip()]
    if len(parts) < 2:
        return None

    matched_categories: list[str] = []
    for part in parts:
        part_canonical = _match_single_section(part)
        if part_canonical is None:
            return None
        if part_canonical not in matched_categories:
            matched_categories.append(part_canonical)

    return matched_categories if matched_categories else None


def _classify_combined_entry(entry_text: str, categories: list[str]) -> str | None:
    """Conservatively classify an entry from a combined heading without fabricating labels."""
    allowed = set(categories)
    scores: dict[str, int] = {}
    has_leadership_office = bool(_LEADERSHIP_STRONG_RE.search(entry_text))
    has_leadership_signal = has_leadership_office or bool(_LEADERSHIP_SIGNAL_RE.search(entry_text))

    if "certifications" in allowed:
        cert_score = 0
        if _CERTIFICATION_STRONG_RE.search(entry_text):
            cert_score += 3
        elif _CERTIFICATION_TRAINING_RE.search(entry_text) and not has_leadership_office:
            cert_score += 1
        if _CERTIFICATION_PLATFORM_RE.search(entry_text) and not (
            has_leadership_office and not _CERTIFICATION_STRONG_RE.search(entry_text)
        ):
            cert_score += 2
        if cert_score:
            scores["certifications"] = cert_score

    if "achievements" in allowed and _ACHIEVEMENT_SIGNAL_RE.search(entry_text):
        scores["achievements"] = 3

    if "leadership" in allowed and has_leadership_signal:
        scores["leadership"] = 3 if has_leadership_office else 2

    if "internships" in allowed and _INTERNSHIP_COMBINED_RE.search(entry_text):
        intern_score = 3
        if "|" in entry_text or re.search(r"\b(?:19|20)\d{2}\b", entry_text):
            intern_score += 1
        scores["internships"] = intern_score

    if (
        "experience" in allowed
        and _EXPERIENCE_ROLE_RE.search(entry_text)
        and ("|" in entry_text or re.search(r"\b(?:19|20)\d{2}\b", entry_text))
    ):
        scores["experience"] = 3

    if "projects" in allowed:
        proj_score = 0
        if _PROJECT_COMBINED_STRONG_RE.search(entry_text):
            proj_score += 3
        if "|" in entry_text and not _INTERNSHIP_COMBINED_RE.search(entry_text):
            proj_score += 2
        if "\n" in entry_text and re.search(
            r"\b(?:built|developed|implemented|architected|designed|deployed)\b",
            entry_text,
            re.I,
        ):
            proj_score += 2
        if proj_score:
            scores["projects"] = proj_score

    if not scores:
        return None

    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    top_cat, top_score = ranked[0]
    if top_score < 2:
        return None
    if len(ranked) > 1 and ranked[1][1] == top_score:
        if (
            {top_cat, ranked[1][0]} == {"leadership", "certifications"}
            and has_leadership_office
            and not _CERTIFICATION_STRONG_RE.search(entry_text)
        ):
            return "leadership"
        return None
    return top_cat


_PROJECT_NUMBERED_PREFIX_RE = re.compile(r"^\s*(?:\d+[.)]|\[\d+\])\s+(?=\S)")
_PROJECT_NUMBERED_RE = re.compile(r"^\s*(?:\d+[.)]|\[\d+\])\s+\S+")
_PROJECT_META_LABEL_RE = re.compile(
    r"^(?:tech(?:nologies)?(?:\s+stack|\s+used)?|stack|tools?|built\s+with|"
    r"links?|urls?|github|repo(?:sitory)?|demo|live(?:\s+demo)?|"
    r"dates?|duration|timeline|description|overview|summary)\s*:",
    re.I,
)
_PROJECT_URL_ONLY_RE = re.compile(
    r"^(?:https?://\S+|(?:www\.)?(?:github|gitlab|bitbucket)\.\w+/\S+)$",
    re.I,
)
_PROJECT_DATE_ONLY_RE = re.compile(
    r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
    r"(?:spring|summer|fall|autumn|winter)\s+\d{4}|\d{4})"
    r"(?:\s*[-–—to]+\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
    r"(?:spring|summer|fall|autumn|winter)\s+\d{4}|\d{4}|present|current|ongoing))?$",
    re.I,
)
_SUB_BULLET_MARKER_RE = re.compile(r"^\s*[◦○▪▫]\s+")
_LOWER_OR_DIGIT_START_RE = re.compile(r"^[a-z0-9%]")
_CONTINUATION_TAIL_RE = re.compile(
    r"(?:[,;:/]|(?:\b(?:and|or|with|using|for|to|in|of|the|a|an|including|via|through|across|from|on|by)))$",
    re.I,
)
_ACTION_BULLET_START_RE = re.compile(
    r"^(?:built|developed|implemented|designed|created|engineered|architected|"
    r"integrated|deployed|automated|optimized|optimised|reduced|increased|improved|"
    r"added|managed|led|authored|configured|tested|wrote|maintained|migrated|"
    r"refactored|analyzed|analysed|researched|evaluated|trained|fine[\s-]?tuned|"
    r"scraped|parsed|visualized|visualised|supported|handled|enabled|served|scaled|"
    r"secured|monitored|orchestrated|streamlined|delivered|collaborated|launched|"
    r"published|extracted|indexed|cached|resolved|fixed|using|utilized|utilised)\b",
    re.I,
)
_PROJECT_HEADER_DATE_OR_URL_RE = re.compile(
    r"(?:https?://\S+|(?:www\.)?(?:github|gitlab|bitbucket)\.\w+/\S+|"
    r"\((?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
    r"(?:spring|summer|fall|autumn|winter)\s+\d{4}|\d{4})"
    r"(?:\s*[-–—to]+\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
    r"\d{4}|present|current|ongoing))?\)\s*$)",
    re.I,
)


def extract_project_title(header_line: str) -> str:
    """Clean numbering, bullets, inline pipes, and trailing URLs/dates from a project title."""
    cleaned = _PROJECT_NUMBERED_PREFIX_RE.sub("", header_line, count=1).strip()
    cleaned = _BULLET_PREFIX_RE.sub("", cleaned).strip()
    cleaned = re.sub(r"^(?:project(?:\s+title|\s+name)?|title)\s*:\s*", "", cleaned, flags=re.I)
    if "|" in cleaned:
        cleaned = cleaned.split("|", 1)[0].strip()
    cleaned = re.sub(
        r"\s*[-–—]\s*(?:https?://\S+|(?:www\.)?\S+\.\w+/\S+)$", "", cleaned, flags=re.I
    )
    cleaned = re.sub(
        r"\s*\(?(?:https?://\S+|(?:www\.)?(?:github|gitlab|bitbucket)\.\w+/\S+)\)?$",
        "",
        cleaned,
        flags=re.I,
    )
    cleaned = re.sub(
        r"\s*\((?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
        r"(?:spring|summer|fall|autumn|winter)\s+\d{4}|\d{4})"
        r"(?:\s*[-–—to]+\s*(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
        r"\d{4}|present|current|ongoing))?\)\s*$",
        "",
        cleaned,
        flags=re.I,
    ).strip()
    return cleaned.strip(" -–—:") or header_line.strip()


def split_project_blocks(content: str) -> list[list[str]]:
    """Split a Projects section into individual project line blocks without merging projects."""
    blocks: list[list[str]] = []
    current: list[str] = []
    current_raw: list[str] = []
    saw_blank = False

    def _is_nested_sub_bullet(raw_line: str) -> bool:
        stripped = raw_line.strip()
        if _SUB_BULLET_MARKER_RE.match(stripped):
            return True
        indent = len(raw_line) - len(raw_line.lstrip())
        return indent >= 2 and bool(_BULLET_PREFIX_RE.match(stripped))

    def _has_project_body(lines: list[str]) -> bool:
        return any(
            _BULLET_PREFIX_RE.match(item)
            or _PROJECT_META_LABEL_RE.match(item)
            or _PROJECT_URL_ONLY_RE.match(item)
            for item in lines[1:]
        )

    def _looks_like_csv_continuation(candidate: str) -> bool:
        if "," not in candidate or "|" in candidate or _PROJECT_NUMBERED_RE.match(candidate):
            return False
        parts = [p.strip() for p in candidate.rstrip(".").split(",") if p.strip()]
        return len(parts) >= 2 and all(1 <= len(part.split()) <= 4 for part in parts)

    def _looks_like_wrapped_continuation(
        prev_line: str, candidate: str, *, next_is_nested_or_meta: bool, after_blank: bool
    ) -> bool:
        if _LOWER_OR_DIGIT_START_RE.match(candidate):
            return True
        if _CONTINUATION_TAIL_RE.search(prev_line.strip()):
            return True
        return bool(
            not after_blank
            and not next_is_nested_or_meta
            and _looks_like_csv_continuation(candidate)
        )

    def _looks_like_project_title(line: str) -> bool:
        if _PROJECT_META_LABEL_RE.match(line) or _PROJECT_URL_ONLY_RE.match(line):
            return False
        if _PROJECT_DATE_ONLY_RE.match(line):
            return False
        if line.endswith(".") and "|" not in line and not _PROJECT_NUMBERED_RE.match(line):
            return False
        return not (
            len(line.split()) > 16 and "|" not in line and not _PROJECT_NUMBERED_RE.match(line)
        )

    def _is_strong_project_header_bullet(bullet_line: str, *, next_is_nested_or_meta: bool) -> bool:
        stripped = _BULLET_PREFIX_RE.sub("", bullet_line).strip()
        return (
            "|" in stripped
            or next_is_nested_or_meta
            or bool(_PROJECT_HEADER_DATE_OR_URL_RE.search(stripped))
        )

    raw_lines = content.splitlines()
    for idx, raw in enumerate(raw_lines):
        line = raw.strip()
        if not line:
            saw_blank = True
            continue

        if not current:
            current = [line]
            current_raw = [raw]
            saw_blank = False
            continue

        if (
            _PROJECT_META_LABEL_RE.match(line)
            or _PROJECT_URL_ONLY_RE.match(line)
            or _PROJECT_DATE_ONLY_RE.match(line)
        ):
            current.append(line)
            current_raw.append(raw)
            saw_blank = False
            continue

        if _PROJECT_NUMBERED_RE.match(line):
            blocks.append(current)
            current = [line]
            current_raw = [raw]
            saw_blank = False
            continue

        next_raw = next((item for item in raw_lines[idx + 1 :] if item.strip()), "")
        next_stripped = next_raw.strip()
        next_is_nested_or_meta = bool(
            next_stripped
            and (
                _PROJECT_META_LABEL_RE.match(next_stripped)
                or _PROJECT_URL_ONLY_RE.match(next_stripped)
                or _is_nested_sub_bullet(next_raw)
            )
        )

        is_bullet = bool(_BULLET_PREFIX_RE.match(line))
        first_is_bullet = bool(_BULLET_PREFIX_RE.match(current[0]))

        if is_bullet:
            stripped_bullet = _BULLET_PREFIX_RE.sub("", line).strip()
            bullet_is_strong_header = _is_strong_project_header_bullet(
                line, next_is_nested_or_meta=next_is_nested_or_meta
            )
            if not first_is_bullet:
                if (
                    bullet_is_strong_header
                    and not _is_nested_sub_bullet(raw)
                    and (_has_project_body(current) or saw_blank)
                ):
                    blocks.append(current)
                    current = [line]
                    current_raw = [raw]
                else:
                    current.append(line)
                    current_raw.append(raw)
            elif _is_nested_sub_bullet(raw) and not _is_nested_sub_bullet(current_raw[0]):
                current.append(line)
                current_raw.append(raw)
            elif bullet_is_strong_header:
                blocks.append(current)
                current = [line]
                current_raw = [raw]
            else:
                first_stripped = _BULLET_PREFIX_RE.sub("", current[0]).strip()
                first_is_strong_header = (
                    "|" in first_stripped
                    or bool(_PROJECT_HEADER_DATE_OR_URL_RE.search(first_stripped))
                    or any(
                        _PROJECT_META_LABEL_RE.match(item)
                        or _PROJECT_URL_ONLY_RE.match(item)
                        or _SUB_BULLET_MARKER_RE.match(item)
                        for item in current[1:]
                    )
                )
                is_action_or_prose = (
                    bool(_ACTION_BULLET_START_RE.match(stripped_bullet))
                    or stripped_bullet.endswith(".")
                    or len(stripped_bullet.split()) > 10
                )
                next_is_action_bullet = bool(
                    next_stripped
                    and _BULLET_PREFIX_RE.match(next_stripped)
                    and _ACTION_BULLET_START_RE.match(
                        _BULLET_PREFIX_RE.sub("", next_stripped).strip()
                    )
                )
                if not is_action_or_prose and (
                    (
                        len(current) == 1
                        and not first_is_strong_header
                        and not _ACTION_BULLET_START_RE.match(first_stripped)
                    )
                    or next_is_action_bullet
                    or saw_blank
                ):
                    blocks.append(current)
                    current = [line]
                    current_raw = [raw]
                else:
                    current.append(line)
                    current_raw.append(raw)
            saw_blank = False
            continue

        # Non-bullet, non-metadata line
        if (
            (_has_project_body(current) or (saw_blank and len(current) >= 1))
            and not _looks_like_wrapped_continuation(
                current[-1],
                line,
                next_is_nested_or_meta=next_is_nested_or_meta,
                after_blank=saw_blank,
            )
            and _looks_like_project_title(line)
        ) or (first_is_bullet and "|" in line):
            blocks.append(current)
            current = [line]
            current_raw = [raw]
        else:
            current.append(line)
            current_raw.append(raw)
        saw_blank = False

    if current:
        blocks.append(current)
    return blocks


def _group_combined_entries(lines: list[str], categories: list[str]) -> list[str]:
    entries: list[str] = []
    current: list[str] = []

    def _flush() -> None:
        if current:
            entries.append("\n".join(current).strip())
            current.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            _flush()
            continue
        if _BULLET_PREFIX_RE.match(line):
            if current and not _BULLET_PREFIX_RE.match(current[0]):
                parent_cat = _classify_combined_entry("\n".join(current), categories)
                stripped_bullet = _BULLET_PREFIX_RE.sub("", line).strip()
                bullet_has_header_markers = (
                    "|" in stripped_bullet
                    or bool(_PROJECT_COMBINED_STRONG_RE.search(stripped_bullet))
                    or bool(_CERTIFICATION_STRONG_RE.search(stripped_bullet))
                    or bool(_ACHIEVEMENT_SIGNAL_RE.search(stripped_bullet))
                    or bool(_LEADERSHIP_STRONG_RE.search(stripped_bullet))
                )
                bullet_cat = (
                    _classify_combined_entry(line, categories)
                    if bullet_has_header_markers
                    else None
                )
                if bullet_cat is None or parent_cat == bullet_cat:
                    current.append(line)
                    continue
            _flush()
            entries.append(line)
            continue
        if current and _BULLET_PREFIX_RE.match(current[-1]):
            _flush()
        current.append(line)
    _flush()
    return entries


def _split_combined_section(
    *,
    original_heading: str,
    categories: list[str],
    lines: list[str],
) -> list[ResumeSection]:
    """Split lines under a combined heading into classified sub-sections while keeping all text."""
    grouped: dict[str, list[str]] = {}
    order: list[str] = []
    active_sub_category: str | None = None
    pending_lines: list[str] = []

    def _append_entry(category: str, text: str) -> None:
        if category not in grouped:
            grouped[category] = []
            order.append(category)
        grouped[category].append(text)

    def _flush_pending() -> None:
        if not pending_lines:
            return
        for entry in _group_combined_entries(pending_lines, categories):
            if active_sub_category is not None:
                _append_entry(active_sub_category, entry)
            else:
                classified = _classify_combined_entry(entry, categories)
                _append_entry(classified or "general", entry)
        pending_lines.clear()

    for raw in lines:
        line = raw.strip()
        if line and not _BULLET_PREFIX_RE.match(line):
            sub_match = _match_single_section(_clean_heading_text(line))
            if sub_match is not None and sub_match in categories:
                _flush_pending()
                active_sub_category = sub_match
                continue
        pending_lines.append(line)

    _flush_pending()

    return [
        ResumeSection(
            canonical_name=cat,
            original_heading=original_heading,
            content="\n".join(grouped[cat]).strip(),
        )
        for cat in order
        if grouped[cat]
    ]
