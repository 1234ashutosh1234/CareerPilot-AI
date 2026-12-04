"""Phase 2 tests for resume upload, PDF/DOCX extraction, scanned PDF detection, RAG, and profile."""

import struct
import zlib
from io import BytesIO
from typing import Any

import docx
import pymupdf
import pytest
from httpx import AsyncClient


def _build_text_pdf_bytes() -> bytes:
    open_pdf: Any = pymupdf.open
    doc: Any = open_pdf()
    page = doc.new_page()
    lines = [
        "Priya Sharma",
        (
            "priya.sharma@example.com | +1-415-555-0199 | "
            "linkedin.com/in/priyasharma | github.com/priyasharma"
        ),
        "",
        "Education",
        "National Institute of Technology",
        "B.Tech in Computer Science",
        "Graduation Year: 2025 | CGPA: 9.1/10",
        "",
        "Technical Skills",
        "Languages: Python, TypeScript, SQL",
        "Frameworks: FastAPI, React, LangGraph",
        "Databases: PostgreSQL, pgvector, Redis",
        "AI/ML: RAG, Sentence Transformers, LLMs",
        "",
        "Internship Experience",
        "AI Engineering Intern - Acme Cloud",
        "- Built RAG document search pipeline using PostgreSQL and pgvector.",
        "- Reduced API latency by 35% with FastAPI async workers.",
        "",
        "Projects",
        "CareerPilot Prototype",
        "- Implemented PDF resume parser and React dashboard with TypeScript.",
        "",
        "Certifications",
        "- AWS Certified Cloud Practitioner 2024",
        "",
        "Achievements",
        "- Winner, National AI Hackathon 2024",
    ]
    y = 50
    for line in lines:
        page.insert_text((45, y), line, fontsize=10)
        y += 18
    return bytes(doc.tobytes())


def _build_scanned_image_pdf_bytes() -> bytes:
    """Create a PDF containing only a valid PNG image and zero selectable text."""
    width, height = 40, 40
    raw_scanlines = b"".join(b"\x00" + (b"\xff\x00\x00" * width) for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_scanlines))
        + chunk(b"IEND", b"")
    )

    open_pdf: Any = pymupdf.open
    doc: Any = open_pdf()
    page = doc.new_page()
    rect_fn: Any = pymupdf.Rect
    page.insert_image(rect_fn(50, 50, 300, 300), stream=png_bytes)
    return bytes(doc.tobytes())


def _build_docx_bytes() -> bytes:
    document = docx.Document()
    document.add_paragraph("Priya Sharma")
    document.add_paragraph("priya.sharma@example.com")
    document.add_heading("Education", level=2)
    document.add_paragraph("National Institute of Technology")
    document.add_paragraph("B.Tech Computer Science, 2025, CGPA: 9.2/10")
    document.add_heading("Technical Skills", level=2)
    document.add_paragraph("Python, Go, FastAPI, Django, PostgreSQL, Redis, RAG, NLP")
    document.add_heading("Projects", level=2)
    document.add_paragraph("Distributed Vector Indexer")
    document.add_paragraph(
        "- Built semantic search over technical resumes using Sentence Transformers."
    )
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


async def _register_and_auth_headers(client: AsyncClient, email: str) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword123!",
            "full_name": "Test Candidate",
        },
    )
    client.cookies.clear()
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    access_cookie = client.cookies.get("cp_access") or ""
    refresh_cookie = client.cookies.get("cp_refresh") or ""
    csrf_cookie = client.cookies.get("cp_csrf") or ""
    client.cookies.clear()
    cookie_header = (
        f"cp_access={access_cookie}; cp_refresh={refresh_cookie}; cp_csrf={csrf_cookie}"
    )
    return {"Cookie": cookie_header, "X-CSRF-Token": csrf_cookie}


@pytest.mark.asyncio
async def test_pdf_docx_upload_versioning_rag_and_profile_persistence(client: AsyncClient) -> None:
    headers = await _register_and_auth_headers(client, "priya@example.com")

    # 1. Upload real PDF resume (v1)
    pdf_bytes = _build_text_pdf_bytes()
    upload_v1 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("priya_resume.pdf", pdf_bytes, "application/pdf")},
        data={"title": "Primary Resume"},
    )
    assert upload_v1.status_code == 201
    v1_data = upload_v1.json()
    assert v1_data["version_number"] == 1
    assert v1_data["is_current"] is True
    assert v1_data["parse_status"] == "completed"
    assert v1_data["parsed_data"]["candidate_name"] == "Priya Sharma"
    assert v1_data["parsed_data"]["graduation_year"] == 2025
    assert v1_data["parsed_data"]["cgpa"] == "9.1/10"
    assert "Python" in v1_data["parsed_data"]["programming_languages"]
    assert "FastAPI" in v1_data["parsed_data"]["frameworks"]
    assert "PostgreSQL" in v1_data["parsed_data"]["databases"]
    assert "RAG" in v1_data["parsed_data"]["ai_ml_skills"]
    assert len(v1_data["parsed_data"]["internship_experience"]) >= 1
    assert len(v1_data["parsed_data"]["projects"]) >= 1
    assert len(v1_data["chunks"]) >= 1
    assert "storage_key" not in v1_data

    # 2. Verify private download succeeds for owner, fails without auth
    dl_ok = await client.get(f"/api/v1/resumes/{v1_data['id']}/download", headers=headers)
    assert dl_ok.status_code == 200
    assert dl_ok.content == pdf_bytes

    dl_unauth = await client.get(f"/api/v1/resumes/{v1_data['id']}/download")
    assert dl_unauth.status_code == 401

    # 3. Upload DOCX replacement (v2)
    docx_bytes = _build_docx_bytes()
    upload_v2 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "priya_v2.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"replace_resume_id": v1_data["id"]},
    )
    assert upload_v2.status_code == 201
    v2_data = upload_v2.json()
    assert v2_data["version_number"] == 2
    assert v2_data["is_current"] is True
    assert v2_data["parent_resume_id"] == v1_data["id"]

    # 4. Version history shows both versions with v2 current and v1 archived
    list_resp = await client.get("/api/v1/resumes", headers=headers)
    assert list_resp.status_code == 200
    versions = list_resp.json()
    assert len(versions) == 2
    assert versions[0]["version_number"] == 2 and versions[0]["is_current"] is True
    assert versions[1]["version_number"] == 1 and versions[1]["is_current"] is False

    # 5. Semantic RAG search returns hits with version and section citations
    search_resp = await client.post(
        "/api/v1/resumes/search",
        headers=headers,
        json={"query": "Sentence Transformers vector search", "top_k": 3},
    )
    assert search_resp.status_code == 200
    hits = search_resp.json()["results"]
    assert len(hits) >= 1
    assert hits[0]["section_name"]
    assert hits[0]["resume_version"] in (1, 2)

    # 6. Edit profile and confirm persistence across subsequent GET
    update_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "full_name": "Priya K. Sharma",
            "cgpa": "9.3/10",
            "programming_languages": ["Python", "TypeScript", "Rust"],
        },
    )
    assert update_resp.status_code == 200
    get_profile = await client.get("/api/v1/profile", headers=headers)
    assert get_profile.status_code == 200
    profile = get_profile.json()
    assert profile["full_name"] == "Priya K. Sharma"
    assert profile["cgpa"] == "9.3/10"
    assert "Rust" in profile["programming_languages"]

    # 7. Cross-user isolation: another user cannot read or delete Priya's resume
    other_headers = await _register_and_auth_headers(client, "other@example.com")
    forbidden_get = await client.get(f"/api/v1/resumes/{v2_data['id']}", headers=other_headers)
    assert forbidden_get.status_code == 404

    # 8. Deleting v2 promotes v1 back to current
    del_resp = await client.delete(f"/api/v1/resumes/{v2_data['id']}", headers=headers)
    assert del_resp.status_code == 200
    remaining = (await client.get("/api/v1/resumes", headers=headers)).json()
    assert len(remaining) == 1
    assert remaining[0]["id"] == v1_data["id"]
    assert remaining[0]["is_current"] is True


@pytest.mark.asyncio
async def test_scanned_pdf_and_invalid_file_validation(client: AsyncClient) -> None:
    headers = await _register_and_auth_headers(client, "scan@example.com")

    scanned_pdf = _build_scanned_image_pdf_bytes()
    scan_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("scanned.pdf", scanned_pdf, "application/pdf")},
    )
    assert scan_resp.status_code == 422
    err = scan_resp.json()["error"]
    assert err["code"] == "OCR_REQUIRED"
    assert "OCR" in err["message"]

    fake_pdf = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("malware.pdf", b"not-a-pdf-header", "application/pdf")},
    )
    assert fake_pdf.status_code == 400
    assert fake_pdf.json()["error"]["code"] == "UNSUPPORTED_FILE"


@pytest.mark.asyncio
async def test_groq_llm_structured_extraction_and_grounding(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    import httpx

    from app.core.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key-placeholder")
    get_settings.cache_clear()

    groq_json = {
        "candidate_name": "Priya Sharma",
        "contact_details": {
            "email": "priya.sharma@example.com",
            "phone": "+1-415-555-0199",
            "location": None,
            "linkedin": "linkedin.com/in/priyasharma",
            "github": "github.com/priyasharma",
            "portfolio": None,
        },
        "headline": None,
        "summary": None,
        "education": [
            {
                "institution": "National Institute of Technology",
                "degree": "B.Tech in Computer Science",
                "field_of_study": "Computer Science",
                "graduation_year": 2025,
                "cgpa": "9.1/10",
                "location": None,
                "evidence_text": "National Institute of Technology | B.Tech in Computer Science",
                "source_section": "Education",
            }
        ],
        "graduation_year": 2025,
        "cgpa": "9.1/10",
        "programming_languages": ["Python", "TypeScript", "SQL"],
        "frameworks": ["FastAPI", "React", "LangGraph"],
        "databases": ["PostgreSQL", "pgvector", "Redis"],
        "ai_ml_skills": ["RAG", "Sentence Transformers", "LLMs"],
        "internship_experience": [
            {
                "company": "Acme Cloud",
                "role": "AI Engineering Intern",
                "start_date": None,
                "end_date": None,
                "location": None,
                "is_internship": True,
                "bullets": ["Built RAG document search pipeline using PostgreSQL and pgvector."],
                "evidence_text": "AI Engineering Intern - Acme Cloud",
                "source_section": "Internship Experience",
            }
        ],
        "experience": [],
        "projects": [
            {
                "name": "CareerPilot Prototype",
                "description": "Implemented PDF resume parser and React dashboard with TypeScript.",
                "technologies": ["Python", "React", "TypeScript"],
                "link": None,
                "bullets": ["Implemented PDF resume parser and React dashboard with TypeScript."],
                "evidence_text": "CareerPilot Prototype",
                "source_section": "Projects",
            }
        ],
        "certifications": [
            {
                "name": "AWS Certified Cloud Practitioner",
                "issuer": "AWS",
                "year": "2024",
                "evidence_text": "AWS Certified Cloud Practitioner 2024",
                "source_section": "Certifications",
            }
        ],
        "achievements": [
            {
                "title": "Winner, National AI Hackathon 2024",
                "description": None,
                "evidence_text": "Winner, National AI Hackathon 2024",
                "source_section": "Achievements",
            }
        ],
    }

    class FakeAsyncClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> "FakeAsyncClient":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def post(self, *args: object, **kwargs: object) -> httpx.Response:
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": json.dumps(groq_json)}}]},
                request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    headers = await _register_and_auth_headers(client, "groqtest@example.com")
    resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("priya_resume.pdf", _build_text_pdf_bytes(), "application/pdf")},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["parsed_data"]["extraction_provider"] == "groq"
    assert data["parsed_data"]["headline"] is None
    assert data["parsed_data"]["education"][0]["source_section"] == "Education"
    assert data["parsed_data"]["internship_experience"][0]["source_section"] == (
        "Internship Experience"
    )


@pytest.mark.asyncio
async def test_upload_rejects_empty_oversized_invalid_and_zip_bomb_files(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    from app.core.config import get_settings
    from app.core.exceptions import UnsupportedFileError
    from app.services.resume_parser import read_limited_upload

    headers = await _register_and_auth_headers(client, "uploadsec@example.com")

    # 1. Empty file rejected
    empty_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert empty_resp.status_code == 400
    assert empty_resp.json()["error"]["code"] == "UNSUPPORTED_FILE"

    # 2. Streaming reader aborts before buffering entire oversized stream
    class CountingOversizedStream:
        def __init__(self) -> None:
            self.calls = 0

        async def read(self, size: int = -1, /) -> bytes:
            self.calls += 1
            return b"x" * 600_000

    stream = CountingOversizedStream()
    with pytest.raises(UnsupportedFileError, match="maximum allowed size"):
        await read_limited_upload(stream, max_bytes=1_000_000, max_size_mb=1)
    assert stream.calls == 2

    # 3. Endpoint enforces MAX_RESUME_SIZE_MB limit
    monkeypatch.setenv("MAX_RESUME_SIZE_MB", "1")
    get_settings.cache_clear()
    oversized_pdf = b"%PDF-1.4\n" + (b"0" * (1_100_000))
    oversized_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("huge.pdf", oversized_pdf, "application/pdf")},
    )
    assert oversized_resp.status_code == 400
    assert oversized_resp.json()["error"]["code"] == "UNSUPPORTED_FILE"

    monkeypatch.setenv("MAX_RESUME_SIZE_MB", "10")
    get_settings.cache_clear()

    # 4. Unsupported extension and mismatched MIME rejected
    txt_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert txt_resp.status_code == 400
    assert txt_resp.json()["error"]["code"] == "UNSUPPORTED_FILE"

    bad_mime_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("resume.pdf", _build_text_pdf_bytes(), "text/html")},
    )
    assert bad_mime_resp.status_code == 400
    assert bad_mime_resp.json()["error"]["code"] == "UNSUPPORTED_FILE"

    # 5. Corrupted PDF and corrupted DOCX rejected cleanly
    corrupt_pdf = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("corrupt.pdf", b"%PDF-1.4\nnot-valid-pdf-xref", "application/pdf")},
    )
    assert corrupt_pdf.status_code == 400
    assert corrupt_pdf.json()["error"]["code"] == "UNSUPPORTED_FILE"

    corrupt_docx = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "corrupt.docx",
                b"PK\x03\x04corrupted-zip-body",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert corrupt_docx.status_code == 400
    assert corrupt_docx.json()["error"]["code"] == "UNSUPPORTED_FILE"

    # 6. Plain ZIP missing DOCX OPC structure rejected
    plain_zip_buf = BytesIO()
    with zipfile.ZipFile(plain_zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("random.txt", "not a docx")
    plain_zip_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "fake.docx",
                plain_zip_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert plain_zip_resp.status_code == 400
    assert plain_zip_resp.json()["error"]["code"] == "UNSUPPORTED_FILE"

    # 7. DOCX ZIP bomb (small compressed payload, >50 MB uncompressed) rejected before python-docx
    bomb_buf = BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", b"A" * (51 * 1024 * 1024))
    bomb_bytes = bomb_buf.getvalue()
    assert len(bomb_bytes) < 512 * 1024
    bomb_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "bomb.docx",
                bomb_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert bomb_resp.status_code == 400
    assert bomb_resp.json()["error"]["code"] == "UNSUPPORTED_FILE"


@pytest.mark.asyncio
async def test_download_security_headers_and_filename_sanitization(
    client: AsyncClient, db_session: Any
) -> None:
    from uuid import UUID

    from sqlalchemy import select

    from app.models.resume import Resume
    from app.utils import build_content_disposition, sanitize_filename

    # Unit checks for CR/LF, traversal, quotes, semicolons, and Unicode filenames
    assert (
        sanitize_filename('../../evil\r\nX-Injected: 1";test.pdf')
        == "evilX-Injected: 1_test.pdf"
    )
    disp_crlf = build_content_disposition('resume\r\nSet-Cookie: a=b;"evil".pdf')
    assert "\r" not in disp_crlf
    assert "\n" not in disp_crlf
    assert disp_crlf.startswith('attachment; filename="')
    disp_unicode = build_content_disposition("résumé_2026.pdf")
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9_2026.pdf" in disp_unicode

    # Integration check: simulate a dirty original_filename in DB and verify download headers
    headers = await _register_and_auth_headers(client, "dlsec@example.com")
    upload_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("priya_resume.pdf", _build_text_pdf_bytes(), "application/pdf")},
    )
    assert upload_resp.status_code == 201
    resume_id = UUID(upload_resp.json()["id"])

    row = (await db_session.execute(select(Resume).where(Resume.id == resume_id))).scalar_one()
    row.original_filename = 'my"resume\r\nX-Injected: evil;v1.pdf'
    await db_session.commit()

    dl_resp = await client.get(f"/api/v1/resumes/{resume_id}/download", headers=headers)
    assert dl_resp.status_code == 200
    assert dl_resp.headers.get("x-content-type-options") == "nosniff"
    assert dl_resp.headers.get("cache-control") == "private, no-store"
    assert "x-injected" not in dl_resp.headers
    cd = dl_resp.headers.get("content-disposition", "")
    assert "\r" not in cd and "\n" not in cd
    assert cd == 'attachment; filename="my_resumeX-Injected: evil_v1.pdf"'
