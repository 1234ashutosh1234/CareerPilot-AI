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
    r"credential\s+id|badge|"
    r"(?:oracle|aws|azure|google\s+cloud|gcp|ai|cloud|data|security|database)"
    r"(?:\s+ai|\s+cloud|\s+data)?\s+(?:foundations?|fundamentals?))\b",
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


_STRONG_PROJECT_ARTIFACT_END_RE = re.compile(
    r"\b(?:crm|erp|cms|lms|copilot|simulator|planner|tracker|analy[sz]er|"
    r"dashboard|portal|platform|chatbot|pipeline|marketplace|scanner|scheduler|"
    r"monitor|visuali[sz]er|recommender|classifier|summari[sz]er|workbench|"
    r"builder|toolkit|cli|sdk|bot|app|application|engine|system|tool|suite|"
    r"hub|grid|vault|mesh)\s*(?:\([^)]*\))?$",
    re.I,
)
_EXACT_JOB_ROLE_END_RE = re.compile(
    r"(?:\b(?:teaching|research|graduate|lab|laboratory|faculty|executive|"
    r"personal|administrative)\s+assistant|"
    r"\b(?:intern|internship|engineer|developer|architect|analyst|manager|"
    r"designer|fellow|researcher|co[\s-]?founder|founder|cto|ceo|cfo|coo|vp|"
    r"sre|programmer|technician|officer|coordinator|consultant|scientist|"
    r"specialist|associate|trainee|director|postdoc|instructor|lecturer|"
    r"professor|administrator|lead|leader|member\s+of\s+technical\s+staff|mts))"
    r"\s*(?:\([^)]*\))?$",
    re.I,
)
_ACADEMIC_OR_COMPANY_ASSISTANT_RE = re.compile(
    r"\b(?:teaching|research|graduate|lab|laboratory|faculty|executive|"
    r"personal|administrative)\s+assistant\b",
    re.I,
)
_COMPANY_SUFFIX_HINT_RE = re.compile(
    r"\b(?:inc\.?|incorporated|llc|ltd\.?|limited|corp\.?|corporation|"
    r"gmbh|llp|pvt\.?\s*ltd\.?)\b",
    re.I,
)


def _carve_embedded_projects_from_experience(sec: ResumeSection) -> list[ResumeSection]:
    """Separate embedded project blocks from an experience section when structurally evidenced."""
    if sec.canonical_name not in {"experience", "internships"}:
        return [sec]

    exp_role_re = re.compile(
        r"\b(?:intern|internship|engineer|developer|architect|analyst|manager|"
        r"(?:tech(?:nical)?|team|engineering|project|product|qa|frontend|backend|"
        r"fullstack|full[\s-]+stack|mobile|data|ml|devops|site\s+reliability)\s+lead|"
        r"team\s+leader|co[\s-]+lead|co[\s-]?founder|founder|cto|ceo|cfo|coo|vp|"
        r"member\s+of\s+technical\s+staff|mts|teaching\s+assistant|"
        r"research\s+assistant|research\s+fellow|postdoc|instructor|lecturer|professor|"
        r"(?:product|ui/ux|ux|ui|graphic|visual)\s+designer|sre|programmer|technician|"
        r"fellow|consultant|scientist|specialist|associate|trainee|director|officer|"
        r"coordinator)\b",
        re.I,
    )
    date_re = re.compile(
        r"\b(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
        r"\d{4}[-/]\d{1,2}|(?:19|20)\d{2})\s*(?:[-–—·]+|to)\s*"
        r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
        r"\d{4}[-/]\d{1,2}|(?:19|20)\d{2}|present|current|ongoing)\b",
        re.I,
    )
    strong_project_line_re = re.compile(
        r"(?:^\s*(?:focus|tech(?:nologies)?(?:\s+stack|\s+used)?|stack|tools?|built\s+with|"
        r"github|repo(?:sitory)?|demo|live(?:\s+demo)?)\s*:|"
        r"https?://(?:www\.)?(?:github|gitlab|bitbucket)\.\w+/)",
        re.I,
    )
    dev_bullet_re = re.compile(
        r"^\s*[•●▪▫◦\-*–—]\s+(?:built|developed|implemented|designed|created|engineered|"
        r"architected|integrated|deployed|automated|added|trained|evaluated|parsed)\b",
        re.I,
    )
    project_subheading_re = re.compile(
        r"^(?:key|selected|featured|notable|personal|academic|technical|capstone|side)?\s*"
        r"projects?\s*:?$",
        re.I,
    )

    def _is_pure_date_line(text: str) -> bool:
        stripped_dates = date_re.sub("", _BULLET_PREFIX_RE.sub("", text)).strip(" |,.-–—()")
        return not stripped_dates

    def _is_project_product_title(text: str) -> bool:
        clean = _BULLET_PREFIX_RE.sub("", text).strip()
        if not clean:
            return False
        primary = re.split(r"\s+\|\s+|\s+at\s+", clean, maxsplit=1)[0].strip()
        if _COMPANY_SUFFIX_HINT_RE.search(primary):
            return False
        left_head = re.split(r"\s+[—\-]\s+|,\s+", primary, maxsplit=1)[0].strip()
        if _EXACT_JOB_ROLE_END_RE.search(primary) or _EXACT_JOB_ROLE_END_RE.search(left_head):
            return False
        if _ACADEMIC_OR_COMPANY_ASSISTANT_RE.search(primary):
            return False
        if re.search(
            r"\b(?:intern|internship|co[\s-]?founder|founder|cto|ceo|cfo|coo|"
            r"member\s+of\s+technical\s+staff|director\s+of\s+\w+)\b",
            left_head,
            re.I,
        ):
            return False
        return bool(_STRONG_PROJECT_ARTIFACT_END_RE.search(left_head))

    def _line_has_employment_role(text: str) -> bool:
        clean = _BULLET_PREFIX_RE.sub("", text).strip()
        if not clean:
            return False
        primary = re.split(r"\s+\|\s+|\s+at\s+", clean, maxsplit=1)[0].strip()
        left_head = re.split(r"\s+[—\-]\s+|,\s+", primary, maxsplit=1)[0].strip()
        if _EXACT_JOB_ROLE_END_RE.search(primary) or _EXACT_JOB_ROLE_END_RE.search(left_head):
            return True
        if _is_project_product_title(clean):
            return False
        return bool(exp_role_re.search(clean))

    # First group raw lines into candidate blank-delimited blocks, also splitting right before
    # an explicit project subheading or unbulleted title whose upcoming lines carry
    # project metadata (Focus:/Tech Stack:) or structured bullets after a prior completed entry.
    raw_lines = sec.content.splitlines()
    blocks: list[list[str]] = []
    cur: list[str] = []
    for idx, raw in enumerate(raw_lines):
        line = raw.strip()
        if not line:
            if cur:
                blocks.append(cur)
                cur = []
            continue
        if project_subheading_re.match(line):
            if cur:
                blocks.append(cur)
                cur = []
            continue
        next_two = [item.strip() for item in raw_lines[idx + 1 :] if item.strip()][:2]
        next_line = next_two[0] if next_two else ""
        cur_has_employment = any(
            _line_has_employment_role(c) or date_re.search(c) for c in cur
        )
        cur_has_project_body = any(
            strong_project_line_re.search(c) or dev_bullet_re.match(c) for c in cur[1:]
        )
        cur_ended_item = bool(
            cur
            and (
                _BULLET_PREFIX_RE.match(cur[-1])
                or cur[-1].endswith(".")
                or len(cur) >= 3
            )
        )
        upcoming_has_project_meta = any(strong_project_line_re.search(la) for la in next_two)
        upcoming_is_project_follow = bool(
            cur_has_project_body
            and _BULLET_PREFIX_RE.match(cur[-1])
            and not line[0].islower()
            and not _PROSE_HEADING_REJECT_START_RE.match(line)
            and (
                bool(_BULLET_PREFIX_RE.match(next_line))
                or (bool(date_re.search(next_line)) and len(next_two) >= 2)
            )
        )
        if (
            cur
            and (cur_has_employment or cur_has_project_body)
            and cur_ended_item
            and not _BULLET_PREFIX_RE.match(line)
            and not strong_project_line_re.search(line)
            and not _line_has_employment_role(line)
            and not _is_pure_date_line(line)
            and not date_re.search(line)
            and not line.endswith(".")
            and len(line.split()) <= 12
            and (upcoming_has_project_meta or upcoming_is_project_follow)
        ):
            blocks.append(cur)
            cur = [line]
            continue
        cur.append(line)
    if cur:
        blocks.append(cur)

    if not blocks:
        return [sec]

    exp_blocks: list[str] = []
    proj_blocks: list[str] = []
    in_project_tail = False

    for block in blocks:
        header = _BULLET_PREFIX_RE.sub("", block[0]).strip()
        head_three = "\n".join(block[:3])
        pre_meta_lines = []
        for ln in block[:3]:
            if strong_project_line_re.search(ln) or _BULLET_PREFIX_RE.match(ln):
                break
            pre_meta_lines.append(ln)
        non_date_pre_meta = [ln for ln in pre_meta_lines if not _is_pure_date_line(ln)]
        has_role_in_header = bool(
            any(_line_has_employment_role(ln) for ln in non_date_pre_meta[:2])
        )
        company_header_cue = bool(
            any(_COMPANY_SUFFIX_HINT_RE.search(ln) for ln in non_date_pre_meta[:2])
        )
        has_date_in_header = bool(date_re.search(head_three))
        has_strong_proj = (
            any(strong_project_line_re.search(ln) for ln in block[1:])
            or bool(strong_project_line_re.search(header))
            or _is_project_product_title(header)
        )
        has_emp_cue = (
            has_role_in_header
            or company_header_cue
            or (has_date_in_header and not has_strong_proj)
        )
        has_dev_bullets = any(dev_bullet_re.match(ln) for ln in block[1:])

        if not has_emp_cue and (has_strong_proj or (in_project_tail and has_dev_bullets)):
            proj_blocks.append("\n".join(block))
            in_project_tail = True
        else:
            exp_blocks.append("\n".join(block))
            in_project_tail = False

    if not proj_blocks:
        return [sec]

    result: list[ResumeSection] = []
    if exp_blocks:
        result.append(
            ResumeSection(
                canonical_name=sec.canonical_name,
                original_heading=sec.original_heading,
                content="\n\n".join(exp_blocks).strip(),
            )
        )
    result.append(
        ResumeSection(
            canonical_name="projects",
            original_heading=sec.original_heading,
            content="\n\n".join(proj_blocks).strip(),
        )
    )
    return result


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
            sec = ResumeSection(
                canonical_name=current_categories[0],
                original_heading=current_heading,
                content=content,
            )
            sections.extend(_carve_embedded_projects_from_experience(sec))
            return
        for split_sec in _split_combined_section(
            original_heading=current_heading,
            categories=current_categories,
            lines=buffer,
        ):
            sections.extend(_carve_embedded_projects_from_experience(split_sec))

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


_PROSE_HEADING_REJECT_START_RE = re.compile(
    r"^(?:built|building|developed|developing|implemented|implementing|designed|"
    r"designing|created|creating|engineered|architected|managed|led|worked|"
    r"delivered|delivering|completed|completing|supported|supporting|contributed|"
    r"contributing|maintained|maintaining|assisted|organized|organised|"
    r"participated|collaborated|launched|published|served|scaled|secured|"
    r"monitored|orchestrated|streamlined|achieved|earned|received|writing|running|"
    r"deploying|testing|automating|improving|integrating|migrating|refactoring|"
    r"focused|strong|proficient|experienced|passionate|"
    r"seeking|familiar|knowledge|using|including|applying|several|multiple|"
    r"various|many|some|all|these|those|this|that|the|a|an|my|our)\b",
    re.I,
)
_PROSE_CLAUSE_WORDS_RE = re.compile(
    r"(?:(?<![\-/])\b(?:is|are|was|were|be|been|have|has|had|that|which|where|when|while|"
    r"because|into|from|across|through|various|several|such\s+as|for|with|to|about|"
    r"after|before|during|since|under|over|between|among|against|towards)\b(?![\-/]))",
    re.I,
)
_DESCRIPTIVE_SECTION_SUFFIXES: list[tuple[str, re.Pattern[str]]] = [
    ("internships", re.compile(r"\binternships?(?:\s+experience)?$", re.I)),
    ("projects", re.compile(r"\b(?:projects|project\s+work)$", re.I)),
    ("skills", re.compile(r"\b(?:skills|competencies|technologies|tools)$", re.I)),
    ("certifications", re.compile(r"\bcertifications?$", re.I)),
    ("achievements", re.compile(r"\b(?:achievements?|awards?)$", re.I)),
    (
        "leadership",
        re.compile(r"\b(?:leadership(?:\s+experience)?|positions?\s+of\s+responsibility)$", re.I),
    ),
    ("experience", re.compile(r"\b(?:work\s+|professional\s+)?experience$", re.I)),
    ("education", re.compile(r"\b(?:education|academic\s+details)$", re.I)),
    ("summary", re.compile(r"\b(?:professional\s+|career\s+|executive\s+)?summary$", re.I)),
]


def _match_single_section(candidate: str) -> str | None:
    if not candidate or len(candidate) > 65 or len(candidate.split()) > 6:
        return None
    for canonical, pattern in SECTION_PATTERNS:
        if pattern.match(candidate):
            return canonical
    return None


def _match_prefixed_single_section(candidate: str) -> str | None:
    words = candidate.split()
    if not candidate or len(candidate) > 85 or not (2 <= len(words) <= 8):
        return None
    if ";" in candidate or candidate.count(",") > 1:
        return None
    if re.search(r"\b(?:19|20)\d{2}\b", candidate):
        return None
    if _PROSE_HEADING_REJECT_START_RE.match(candidate) or _PROSE_CLAUSE_WORDS_RE.search(candidate):
        return None
    for canonical, suffix_pattern in _DESCRIPTIVE_SECTION_SUFFIXES:
        if suffix_pattern.search(candidate):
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
    if len(parts) >= 2:
        matched_categories: list[str] = []
        all_matched = True
        for part in parts:
            part_canonical = _match_single_section(part) or _match_prefixed_single_section(part)
            if part_canonical is None:
                all_matched = False
                break
            if part_canonical not in matched_categories:
                matched_categories.append(part_canonical)
        if all_matched and matched_categories:
            return matched_categories

    prefixed = _match_prefixed_single_section(candidate)
    if prefixed is not None:
        return [prefixed]

    return None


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
    r"^(?:focus|tech(?:nologies)?(?:\s+stack|\s+used)?|stack|tools?|built\s+with|"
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
        if len(lines) >= 3 and any(_PROJECT_DATE_ONLY_RE.match(item) for item in lines[1:]):
            return True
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


_KNOWN_BARE_ISSUER_RE = re.compile(
    r"^(?:coursera|udemy|edx|deeplearning\.ai|nptel|udacity|pluralsight|"
    r"datacamp|linkedin\s+learning|microsoft(?:\s+learn)?|amazon\s+web\s+services|aws|"
    r"google(?:\s+cloud)?|gcp|oracle|cisco|comptia|freecodecamp|ibm|meta|"
    r"databricks|snowflake|hackerrank|leetcode)$",
    re.I,
)
_CERT_TIER_OR_TOPIC_RE = re.compile(
    r"\b(?:foundations?|fundamentals?|associate|professional|practitioner|"
    r"architect|specialty|specialization|specialisation|certified|certification|certificate)\b",
    re.I,
)


_ORG_ISSUER_HINT_RE = re.compile(
    r"\b(?:university|institute|college|academy|school|online|press|inc\.?|llc|ltd\.?|"
    r"corp\.?|corporation|foundation|organization|organisation|labs?|team|society|"
    r"council|association|board|ministry|department|issued\s+by|credential\s+id)\b",
    re.I,
)


def _looks_like_issuer_or_meta_part(part: str) -> bool:
    clean = part.strip()
    if not clean:
        return True
    if re.fullmatch(r"(?:19|20)\d{2}", clean):
        return True
    if _KNOWN_BARE_ISSUER_RE.fullmatch(clean):
        return True
    if _ORG_ISSUER_HINT_RE.search(clean):
        return True
    return bool(re.fullmatch(r"(?=.*\d)[A-Z0-9\-/]{3,16}", clean, re.I))


def _is_standalone_cert_or_award_part(part: str) -> bool:
    clean = part.strip()
    if not clean or _looks_like_issuer_or_meta_part(clean):
        return False
    return bool(
        _CERTIFICATION_STRONG_RE.search(clean)
        or _CERT_TIER_OR_TOPIC_RE.search(clean)
        or _ACHIEVEMENT_SIGNAL_RE.search(clean)
        or _LEADERSHIP_STRONG_RE.search(clean)
        or _CERTIFICATION_PLATFORM_RE.search(clean)
    )


def split_multi_entry_line(line: str) -> list[str]:
    """Split pipe- or semicolon-delimited multi-entry lines without splitting cert+issuer pipes."""
    clean = line.strip()
    if not clean:
        return []
    if _PROJECT_META_LABEL_RE.search(clean) or _PROJECT_COMBINED_STRONG_RE.search(clean):
        return [clean]
    if _INTERNSHIP_COMBINED_RE.search(clean):
        return [clean]

    semi_parts = [p.strip() for p in re.split(r"\s*;\s*", clean) if p.strip()]
    semi_standalone = sum(1 for p in semi_parts if _is_standalone_cert_or_award_part(p))
    semi_has_issuer_or_meta = any(
        _looks_like_issuer_or_meta_part(p) for p in semi_parts[1:]
    )
    if (
        len(semi_parts) >= 2
        and (semi_standalone >= 2 or not semi_has_issuer_or_meta)
        and not any(
            re.match(r"^(?:credential\s+id|id)\s*:", p, re.I) or "http" in p.lower()
            for p in semi_parts
        )
    ):
        candidates = semi_parts
    else:
        candidates = [clean]

    final_items: list[str] = []
    for cand in candidates:
        if "|" in cand:
            pipe_parts = [p.strip() for p in cand.split("|") if p.strip()]
            standalone_count = sum(1 for p in pipe_parts if _is_standalone_cert_or_award_part(p))
            has_issuer_or_meta_tail = any(
                _looks_like_issuer_or_meta_part(p) for p in pipe_parts[1:]
            )
            if len(pipe_parts) >= 2 and (standalone_count >= 2 or not has_issuer_or_meta_tail):
                final_items.extend(pipe_parts)
                continue
        final_items.append(cand)
    return final_items


def _parse_inline_category_label(line: str) -> tuple[list[str], str] | None:
    stripped = _BULLET_PREFIX_RE.sub("", line.strip()).strip()
    if ":" not in stripped or "http" in stripped.lower().split(":", 1)[0]:
        return None
    label_part, rest = stripped.split(":", 1)
    label_clean = _clean_heading_text(label_part)
    if not label_clean or len(label_clean.split()) > 6:
        return None
    matched = _match_section_heading(label_clean)
    if matched is None:
        return None
    return matched, rest.strip()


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
        elif current:
            current_cat = _classify_combined_entry("\n".join(current), categories)
            line_cat = _classify_combined_entry(line, categories)
            looks_like_wrapped = (
                line[0].islower()
                or current[-1].endswith((",", ";", ":"))
                or bool(re.match(r"^(?:issued\s+by|by|at|on)\b", line, re.I))
                or bool(re.fullmatch(r"(?:\(?20[0-3]\d\)?|\(?19[89]\d\)?)", line))
            )
            if _parse_inline_category_label(line) is not None or (
                not looks_like_wrapped
                and (
                    (line_cat is not None and current_cat != line_cat)
                    or (line_cat is not None and not line[0].islower())
                    or (current_cat is not None and line_cat is None)
                )
            ):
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
    inline_parent_category: str | None = None
    pending_lines: list[str] = []

    def _append_entry(category: str, text: str) -> None:
        if category not in grouped:
            grouped[category] = []
            order.append(category)
        grouped[category].append(text)

    def _flush_pending() -> None:
        nonlocal inline_parent_category
        if not pending_lines:
            inline_parent_category = None
            return
        forced_cat = inline_parent_category or active_sub_category
        target_cats = [forced_cat] if forced_cat is not None else categories
        for entry in _group_combined_entries(pending_lines, target_cats):
            whole_class = forced_cat or _classify_combined_entry(entry, target_cats)
            if whole_class in {"projects", "internships", "experience", "education"}:
                _append_entry(whole_class, entry)
                continue
            for piece in split_multi_entry_line(entry):
                if forced_cat is not None:
                    _append_entry(forced_cat, piece)
                else:
                    classified = _classify_combined_entry(piece, target_cats)
                    _append_entry(classified or "general", piece)
        pending_lines.clear()
        inline_parent_category = None

    for raw in lines:
        line = raw.strip()
        if not line:
            if inline_parent_category is not None:
                _flush_pending()
            else:
                pending_lines.append(line)
            continue

        inline = _parse_inline_category_label(line)
        if inline is not None:
            label_cats, rest = inline
            scoped = [c for c in label_cats if c in categories] or label_cats
            if not rest and not _BULLET_PREFIX_RE.match(line):
                _flush_pending()
                active_sub_category = scoped[0] if len(scoped) == 1 else None
                continue
            if rest:
                _flush_pending()
                if len(scoped) == 1:
                    active_sub_category = None
                    inline_parent_category = scoped[0]
                    pending_lines.append(rest)
                else:
                    active_sub_category = None
                    for piece in split_multi_entry_line(rest):
                        classified = _classify_combined_entry(piece, scoped)
                        fallback = "certifications" if scoped[0] == "certifications" else "general"
                        _append_entry(classified or fallback, piece)
                continue
        if not _BULLET_PREFIX_RE.match(line):
            if inline_parent_category is not None:
                _flush_pending()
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
