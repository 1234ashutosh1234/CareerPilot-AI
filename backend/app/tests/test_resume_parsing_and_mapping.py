"""Deterministic regression tests for resume sectioning, extraction, chunking, and mapping."""

from io import BytesIO
from typing import Any
from uuid import UUID, uuid4

import docx
import pymupdf
import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.resume_intelligence import ResumeIntelligenceAgent
from app.models.resume import Resume
from app.rag.chunker import chunk_resume_sections
from app.services.resume_parser import split_into_sections, split_project_blocks


def _build_pdf_from_lines(lines: list[str]) -> bytes:
    open_pdf: Any = pymupdf.open
    doc: Any = open_pdf()
    page = doc.new_page()
    y = 40
    for line in lines:
        if y > 780:
            page = doc.new_page()
            y = 40
        page.insert_text((40, y), line, fontsize=9.5)
        y += 15
    return bytes(doc.tobytes())


async def _register_and_auth_headers(client: AsyncClient, email: str) -> dict[str, str]:
    await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "StrongPassword123!",
            "full_name": "Synthetic Candidate",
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
    return {
        "Cookie": f"cp_access={access_cookie}; cp_refresh={refresh_cookie}; cp_csrf={csrf_cookie}",
        "X-CSRF-Token": csrf_cookie,
    }


def test_standard_section_heading_variations() -> None:
    raw = "\n".join(
        [
            "Aarav Patel",
            "aarav.patel@example.com | +1-202-555-0144",
            "PROFESSIONAL SUMMARY",
            "Backend engineer focusing on distributed APIs.",
            "TECHNICAL SKILLS",
            "Python, FastAPI, PostgreSQL",
            "ACADEMIC DETAILS",
            "Metro Institute of Engineering",
            "B.Tech in Computer Science",
            "Expected 2027 | CGPA: 8.7/10",
            "INTERNSHIPS",
            "Backend Intern | Nimbus Systems | May 2025 – Jul 2025",
            "- Built async webhooks.",
            "WORK EXPERIENCE",
            "Software Engineer | Apex Corp | Aug 2025 – Present",
            "- Maintained microservices.",
            "ACADEMIC PROJECTS",
            "Task Mesh",
            "Tech Stack: Python, Redis",
            "- Built worker queue.",
            "LICENSES AND CERTIFICATIONS",
            "- AWS Certified Cloud Practitioner (2024)",
            "AWARDS",
            "- Winner, Campus Hackathon 2024",
            "POSITIONS OF RESPONSIBILITY",
            "- Lead Coordinator, Coding Club",
        ]
    )
    sections = split_into_sections(raw)
    canonical_names = [sec.canonical_name for sec in sections]
    assert canonical_names == [
        "header",
        "summary",
        "skills",
        "education",
        "internships",
        "experience",
        "projects",
        "certifications",
        "achievements",
        "leadership",
    ]


def test_combined_heading_not_absorbed_into_education_and_preserves_unclassified() -> None:
    raw = "\n".join(
        [
            "Meera Nair",
            "meera.nair@example.com",
            "",
            "EDUCATION",
            "Riverdale College of Engineering, Pune, India",
            "Affiliated to Savitribai Phule Pune University",
            "B.E. in Information Technology",
            "Expected 2027 | CGPA: 8.92/10",
            "",
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "• Technical Lead, Open Source Club (2024 – 2025): Mentored 40 junior contributors",
            "• AWS Certified Developer - Associate (Amazon Web Services, 2024)",
            "• Deep Learning Specialization by DeepLearning.AI, 2024",
            "• Winner, Smart Civic Hackathon 2024",
            "• Ranked top 2% in National Algorithmic Challenge",
            "• Active attendee of regional developer meetups",
        ]
    )
    sections = split_into_sections(raw)
    edu_sections = [s for s in sections if s.canonical_name == "education"]
    assert len(edu_sections) == 1
    assert "LEADERSHIP" not in edu_sections[0].content
    assert "AWS Certified" not in edu_sections[0].content

    by_name = {s.canonical_name: s for s in sections}
    assert "leadership" in by_name
    assert "certifications" in by_name
    assert "achievements" in by_name
    assert "general" in by_name  # unclassified text preserved rather than dropped
    assert "Technical Lead, Open Source Club" in by_name["leadership"].content
    assert "AWS Certified Developer - Associate" in by_name["certifications"].content
    assert "Deep Learning Specialization" in by_name["certifications"].content
    assert "Smart Civic Hackathon" in by_name["achievements"].content
    assert "National Algorithmic Challenge" in by_name["achievements"].content
    assert "regional developer meetups" in by_name["general"].content

    for cat in ("leadership", "certifications", "achievements", "general"):
        assert by_name[cat].original_heading == "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS"


@pytest.mark.asyncio
async def test_multiple_projects_extracted_separately_across_formats() -> None:
    raw = "\n".join(
        [
            "Rohan Verma",
            "rohan.verma@example.com",
            "",
            "PROJECTS",
            "1. Distributed Rate Limiter | Go, Redis, Docker | Jan 2025 – Mar 2025",
            "https://github.com/example-user/rate-limiter",
            "Token-bucket gateway for high-throughput services.",
            "• Sustained 25k requests/sec under load tests.",
            "• Added Prometheus latency histograms.",
            "2. Clinical Notes Summarizer",
            "Tech Stack: Python, FastAPI, PostgreSQL",
            "• Built asynchronous document chunking API.",
            "• Reduced review turnaround time by 40%.",
            "Smart Budget Planner",
            "Technologies: TypeScript, React, Tailwind CSS",
            "Tracks recurring expenses from bank exports.",
            "• Added CSV parser with category rules.",
            "• Built responsive budget alerts.",
            "• Log Anomaly Watcher (2024)",
            "  ◦ Implemented streaming syslog ingestion with Kafka.",
        ]
    )
    sections = split_into_sections(raw)
    extracted = await ResumeIntelligenceAgent().extract(sections, raw)

    assert len(extracted.projects) == 4

    p1, p2, p3, p4 = extracted.projects
    assert p1.name == "Distributed Rate Limiter"
    assert p1.link == "https://github.com/example-user/rate-limiter"
    assert p1.dates == "Jan 2025 - Mar 2025"
    assert p1.description == "Token-bucket gateway for high-throughput services."
    assert len(p1.bullets) == 2
    assert {"Go", "Redis", "Docker"}.issubset(set(p1.technologies))

    assert p2.name == "Clinical Notes Summarizer"
    assert p2.link is None  # Never fabricated
    assert p2.dates is None  # Never fabricated
    assert p2.description is None
    assert p2.technologies == ["Python", "FastAPI", "PostgreSQL"]
    assert p2.bullets == [
        "Built asynchronous document chunking API.",
        "Reduced review turnaround time by 40%.",
    ]

    assert p3.name == "Smart Budget Planner"
    assert p3.link is None
    assert p3.dates is None
    assert p3.description == "Tracks recurring expenses from bank exports."
    assert {"TypeScript", "React", "Tailwind CSS"}.issubset(set(p3.technologies))
    assert len(p3.bullets) == 2

    assert p4.name == "Log Anomaly Watcher"
    assert p4.dates == "2024"
    assert p4.link is None
    assert p4.bullets == ["Implemented streaming syslog ingestion with Kafka."]


@pytest.mark.asyncio
async def test_education_internship_experience_cert_and_achievement_mapping() -> None:
    raw = "\n".join(
        [
            "Kavya Iyer",
            "kavya.iyer@example.com",
            "",
            "EDUCATION",
            "Greenfield Institute of Technology, Bengaluru, India",
            "Affiliated to Karnataka State Technological University",
            "B.Tech in Computer Science and Engineering",
            "Expected 2027",
            "CGPA: 9.05/10",
            "",
            "EXPERIENCE",
            "Platform Engineering Intern | CloudScale Labs | May 2025 – Jul 2025 | Remote",
            "• Automated staging migrations and health probes.",
            "Backend Developer | Northstar Systems | Aug 2024 – Apr 2025 | Bengaluru, India",
            "• Built FastAPI billing webhooks.",
            "Junior Systems Engineer - Horizon Tech",
            "• Wrote integration tests without listed employment dates.",
            "",
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "• AWS Certified Developer - Associate",
            "• PostgreSQL Core Training | DataCamp | 2024",
            "• 1st Place, OpenFinTech Hackathon 2024",
            "• President, Women in Computing Chapter (2024 – 2025)",
        ]
    )
    sections = split_into_sections(raw)
    extracted = await ResumeIntelligenceAgent().extract(sections, raw)

    # Education separation and no Expected 2027 inside degree
    assert len(extracted.education) == 1
    edu = extracted.education[0]
    assert edu.institution == "Greenfield Institute of Technology"
    assert edu.university == "Karnataka State Technological University"
    assert edu.degree == "B.Tech"
    assert edu.field_of_study == "Computer Science and Engineering"
    assert edu.graduation_year == 2027
    assert edu.cgpa == "9.05/10"
    assert edu.location == "Bengaluru, India"
    assert "Expected" not in (edu.degree or "")
    assert extracted.graduation_year == 2027
    assert extracted.cgpa == "9.05/10"

    # Internship in Experience section moved exclusively to internship_experience (not duplicated)
    assert len(extracted.internship_experience) == 1
    intern = extracted.internship_experience[0]
    assert intern.role == "Platform Engineering Intern"
    assert intern.company == "CloudScale Labs"
    assert intern.start_date == "May 2025"
    assert intern.end_date == "Jul 2025"
    assert intern.location == "Remote"
    assert intern.is_internship is True
    assert intern.employment_type == "internship"

    assert len(extracted.experience) == 2
    assert all(not exp.is_internship for exp in extracted.experience)
    exp1, exp2 = extracted.experience
    assert exp1.role == "Backend Developer"
    assert exp1.company == "Northstar Systems"
    assert exp1.start_date == "Aug 2024"
    assert exp1.end_date == "Apr 2025"
    assert exp1.location == "Bengaluru, India"
    assert exp1.employment_type == "full_time"

    # Missing dates remain None rather than fabricated or turned into Present
    assert exp2.role == "Junior Systems Engineer"
    assert exp2.company == "Horizon Tech"
    assert exp2.start_date is None
    assert exp2.end_date is None

    # Certifications separated with missing issuer/year preserved as None
    assert len(extracted.certifications) == 2
    cert1, cert2 = extracted.certifications
    assert cert1.name == "AWS Certified Developer - Associate"
    assert cert1.issuer is None
    assert cert1.year is None
    assert cert2.name == "PostgreSQL Core Training"
    assert cert2.issuer == "DataCamp"
    assert cert2.year == "2024"

    # Achievements and leadership separated cleanly
    assert len(extracted.achievements) == 1
    assert "OpenFinTech Hackathon 2024" in extracted.achievements[0].title
    assert len(extracted.leadership) == 1
    assert extracted.leadership[0].role == "President"
    assert extracted.leadership[0].organization == "Women in Computing Chapter"
    assert extracted.leadership[0].dates == "2024 - 2025"


def test_rag_chunk_metadata_retains_project_identity_and_combined_sections() -> None:
    raw = "\n".join(
        [
            "Neha Kulkarni",
            "neha.k@example.com",
            "EDUCATION",
            "City Engineering College",
            "B.Tech in Data Science",
            "Expected 2027 | CGPA: 8.8/10",
            "PROJECTS",
            "1. Policy RAG Search | Python, pgvector",
            "• Indexed compliance docs.",
            "2. Telemetry Collector | Go, Redis",
            "• Batched edge metrics.",
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "• AWS Certified Solutions Architect - Associate (2025)",
            "• Finalist, Regional AI Challenge 2025",
            "• Coordinator, Systems Club (2024 – 2025)",
        ]
    )
    sections = split_into_sections(raw)
    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1)

    project_chunks = [c for c in chunks if c.section_name == "projects"]
    assert len(project_chunks) == 2
    assert project_chunks[0].chunk_metadata["project_title"] == "Policy RAG Search"
    assert project_chunks[0].chunk_metadata["project_index"] == 0
    assert project_chunks[1].chunk_metadata["project_title"] == "Telemetry Collector"
    assert project_chunks[1].chunk_metadata["project_index"] == 1

    edu_chunks = [c for c in chunks if c.section_name == "education"]
    assert len(edu_chunks) == 1
    assert "AWS Certified" not in edu_chunks[0].content
    assert "Regional AI Challenge" not in edu_chunks[0].content
    assert "Systems Club" not in edu_chunks[0].content

    cert_chunks = [c for c in chunks if c.section_name == "certifications"]
    ach_chunks = [c for c in chunks if c.section_name == "achievements"]
    lead_chunks = [c for c in chunks if c.section_name == "leadership"]
    assert len(cert_chunks) == 1
    assert len(ach_chunks) == 1
    assert len(lead_chunks) == 1
    assert (
        cert_chunks[0].chunk_metadata["original_heading"]
        == "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS"
    )


@pytest.mark.asyncio
async def test_resume_upload_syncs_profile_and_retains_raw_text_end_to_end(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    headers = await _register_and_auth_headers(client, "sync-regression@example.com")
    lines = [
        "Devika Rao",
        "devika.rao@example.com | +1-415-555-0188 | github.com/devika-example",
        "EDUCATION",
        "Horizon College of Engineering, Mysuru, India",
        "Affiliated to State Technical University",
        "B.E. in Computer Science",
        "Expected 2027 | CGPA: 9.15/10",
        "INTERNSHIPS",
        "ML Research Intern | VectorMind AI | Jun 2025 – Aug 2025",
        "- Built evaluation harness for RAG retrieval.",
        "PROJECTS",
        "1. Vector Search Service | Python, FastAPI, pgvector",
        "https://github.com/devika-example/vector-search",
        "- Implemented hybrid ranking and query-time metadata filtering.",
        "2. Task Scheduler UI | TypeScript, React",
        "- Built Kanban workflow board with optimistic updates.",
        "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
        "- AWS Certified Cloud Practitioner (Amazon Web Services, 2024)",
        "- Winner, University CodeFest 2024",
        "- Technical Lead, Developer Student Club (2024 – 2025)",
        "- Active attendee of regional developer meetups.",
    ]
    pdf_bytes = _build_pdf_from_lines(lines)

    upload_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("synthetic_resume.pdf", pdf_bytes, "application/pdf")},
    )
    assert upload_resp.status_code == 201
    resume_data = upload_resp.json()
    parsed = resume_data["parsed_data"]

    assert len(parsed["projects"]) == 2
    assert parsed["projects"][0]["name"] == "Vector Search Service"
    assert parsed["projects"][0]["link"] == "https://github.com/devika-example/vector-search"
    assert parsed["projects"][1]["name"] == "Task Scheduler UI"
    assert parsed["projects"][1]["link"] is None
    assert len(parsed["certifications"]) == 1
    assert len(parsed["achievements"]) == 1
    assert len(parsed["leadership"]) == 1

    persisted_resume = await db_session.scalar(
        select(Resume).where(Resume.id == UUID(resume_data["id"]))
    )
    assert persisted_resume is not None
    assert persisted_resume.raw_text is not None
    assert "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS" in persisted_resume.raw_text
    assert "Active attendee of regional developer meetups" in persisted_resume.raw_text
    assert (
        "Implemented hybrid ranking and query-time metadata filtering"
        in persisted_resume.raw_text
    )
    assert "Built Kanban workflow board with optimistic updates" in persisted_resume.raw_text

    chunk_sections = {chunk["section_name"] for chunk in resume_data["chunks"]}
    expected_sections = {
        "education",
        "internships",
        "projects",
        "certifications",
        "achievements",
        "leadership",
    }
    assert expected_sections.issubset(chunk_sections)

    profile_resp = await client.get("/api/v1/profile", headers=headers)
    assert profile_resp.status_code == 200
    profile = profile_resp.json()
    assert profile["graduation_year"] == 2027
    assert profile["cgpa"] == "9.15/10"
    assert profile["education"][0]["institution"] == "Horizon College of Engineering"
    assert profile["education"][0]["university"] == "State Technical University"
    assert profile["education"][0]["degree"] == "B.E."
    assert profile["education"][0]["field_of_study"] == "Computer Science"
    assert len(profile["projects"]) == 2
    assert len(profile["internship_experience"]) == 1
    assert profile["experience"] == []
    assert len(profile["certifications"]) == 1
    assert profile["certifications"][0]["issuer"] == "Amazon Web Services"
    assert len(profile["achievements"]) == 1
    assert "University CodeFest 2024" in profile["achievements"][0]["title"]


@pytest.mark.asyncio
async def test_project_splitting_hyphen_and_dot_bulleted_lists() -> None:
    hyphen_raw = "\n".join(
        [
            "PROJECTS",
            "- Project One | Python",
            "- Built a REST API",
            "- Added authentication",
            "- Project Two | React",
            "- Built a responsive frontend",
            "- Added dashboard functionality",
        ]
    )
    dot_raw = "\n".join(
        [
            "PROJECTS",
            "• Distributed Cache | Go",
            "• Implemented consistent hashing",
            "• Added concurrent request handling",
            "• Resume Analyzer | Python",
            "• Built PDF parsing",
            "• Added structured extraction",
        ]
    )

    agent = ResumeIntelligenceAgent()
    for raw_text, expected_names in [
        (hyphen_raw, ["Project One", "Project Two"]),
        (dot_raw, ["Distributed Cache", "Resume Analyzer"]),
    ]:
        sections = split_into_sections(raw_text)
        blocks = split_project_blocks(sections[0].content)
        assert len(blocks) == 2
        parsed = await agent.extract(sections, raw_text)
        assert [p.name for p in parsed.projects] == expected_names
        assert len(parsed.projects[0].bullets) == 2
        assert len(parsed.projects[1].bullets) == 2


@pytest.mark.asyncio
async def test_unbulleted_project_headings_and_uppercase_wrapped_tech_continuation() -> None:
    unbulleted_raw = "\n".join(
        [
            "PROJECTS",
            "Project Alpha",
            "- Built backend APIs",
            "- Added authentication",
            "Project Beta",
            "Tech Stack: Python, FastAPI",
            "- Implemented background tasks",
        ]
    )
    wrapped_raw = "\n".join(
        [
            "PROJECTS",
            "Project Alpha",
            "• Built REST endpoints",
            "FastAPI, Redis, Docker",
            "• Added authentication",
            "Project Beta",
            "Tech Stack: React, TypeScript",
            "• Developed dashboard",
        ]
    )

    agent = ResumeIntelligenceAgent()
    for raw_text in (unbulleted_raw, wrapped_raw):
        sections = split_into_sections(raw_text)
        parsed = await agent.extract(sections, raw_text)
        assert [p.name for p in parsed.projects] == ["Project Alpha", "Project Beta"]

    wrapped_sections = split_into_sections(wrapped_raw)
    wrapped_parsed = await agent.extract(wrapped_sections, wrapped_raw)
    assert "FastAPI" in wrapped_parsed.projects[0].technologies
    assert "Redis" in wrapped_parsed.projects[0].technologies
    assert wrapped_parsed.projects[0].description is not None
    assert "Docker" in wrapped_parsed.projects[0].description
    assert "React" in wrapped_parsed.projects[1].technologies
    assert "TypeScript" in wrapped_parsed.projects[1].technologies


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("header", "expected_role", "expected_company", "expected_loc"),
    [
        (
            "Backend Developer | Acme Systems, Inc. | Aug 2024 – Apr 2025",
            "Backend Developer",
            "Acme Systems, Inc.",
            None,
        ),
        (
            "Software Engineer | CloudScale, LLC | Jan 2023 – Dec 2023",
            "Software Engineer",
            "CloudScale, LLC",
            None,
        ),
        (
            "Backend Intern | Northstar Ltd. | May 2025 – Jul 2025",
            "Backend Intern",
            "Northstar Ltd.",
            None,
        ),
        (
            "Staff Engineer | Titan Corp. | Feb 2022 – Nov 2024",
            "Staff Engineer",
            "Titan Corp.",
            None,
        ),
        (
            "Systems Engineer | Alpine GmbH | Mar 2021 – Jun 2023",
            "Systems Engineer",
            "Alpine GmbH",
            None,
        ),
        (
            "Analyst | FinBridge Pvt. Ltd. | Jan 2022 – Jan 2024",
            "Analyst",
            "FinBridge Pvt. Ltd.",
            None,
        ),
        (
            "Backend Intern | Nimbus Systems | Hyderabad | May 2025 – Jul 2025",
            "Backend Intern",
            "Nimbus Systems",
            "Hyderabad",
        ),
    ],
)
async def test_experience_company_suffixes_and_single_city_locations(
    header: str,
    expected_role: str,
    expected_company: str,
    expected_loc: str | None,
) -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            header,
            "- Delivered core backend features.",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    combined = parsed.experience + parsed.internship_experience
    assert len(combined) == 1
    assert combined[0].role == expected_role
    assert combined[0].company == expected_company
    assert combined[0].location == expected_loc
    assert combined[0].start_date is not None


@pytest.mark.asyncio
async def test_two_line_experience_header() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Intern",
            "Cloud Corp | May 2024 – Jul 2024",
            "• Built internal tooling",
            "Software Engineer",
            "Apex Corp | Jan 2025 – Present",
            "• Developed backend services",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert len(parsed.internship_experience) == 1
    assert parsed.internship_experience[0].role == "Backend Intern"
    assert parsed.internship_experience[0].company == "Cloud Corp"
    assert len(parsed.experience) == 1
    assert parsed.experience[0].role == "Software Engineer"
    assert parsed.experience[0].company == "Apex Corp"
    assert parsed.experience[0].end_date == "Present"


@pytest.mark.asyncio
async def test_combined_headings_leadership_training_and_mixed_categories() -> None:
    raw_lead = "\n".join(
        [
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "• Led technical training sessions as President, Coding Club",
            "• Google Cloud Certification",
            "• Winner, College Hackathon",
        ]
    )
    agent = ResumeIntelligenceAgent()
    lead_sections = split_into_sections(raw_lead)
    lead_parsed = await agent.extract(lead_sections, raw_lead)
    assert len(lead_parsed.leadership) == 1
    assert "President" in lead_parsed.leadership[0].role
    assert len(lead_parsed.certifications) == 1
    assert "Google Cloud" in lead_parsed.certifications[0].name
    assert len(lead_parsed.achievements) == 1
    assert "Hackathon" in lead_parsed.achievements[0].title

    raw_mixed = "\n".join(
        [
            "INTERNSHIPS & PROJECTS",
            "• Backend Intern | Orbital Labs | May 2025 – Jul 2025",
            "• Telemetry Gateway | Tech Stack: Go, NATS",
            "PROJECTS & CERTIFICATIONS",
            "• Distributed KV Store | Rust, Tokio",
            "• AWS Certified Developer - Associate (2025)",
            "LEADERSHIP / AWARDS",
            "• Vice President, Robotics Society",
            "• 1st Place, Campus Innovation Challenge",
            "• Contributed community outreach coordination",
        ]
    )
    mixed_sections = split_into_sections(raw_mixed)
    mixed_parsed = await agent.extract(mixed_sections, raw_mixed)
    assert len(mixed_parsed.internship_experience) == 1
    assert mixed_parsed.internship_experience[0].company == "Orbital Labs"
    assert len(mixed_parsed.projects) == 2
    assert len(mixed_parsed.certifications) == 1
    assert len(mixed_parsed.leadership) == 1
    assert len(mixed_parsed.achievements) == 1
    assert any(sec.canonical_name == "general" for sec in mixed_sections)


@pytest.mark.asyncio
async def test_affiliated_university_and_consecutive_education_without_blanks() -> None:
    single_raw = "\n".join(
        [
            "EDUCATION",
            "Katihar Engineering College",
            "B.Tech in Computer Science and Engineering | CGPA: 8.8/10",
            "Bihar Engineering University",
        ]
    )
    consecutive_raw = "\n".join(
        [
            "EDUCATION",
            "Katihar Engineering College",
            "B.Tech in Computer Science and Engineering | CGPA: 8.8/10",
            "Bihar Engineering University",
            "Central Public School",
            "Class XII | 2023",
        ]
    )
    agent = ResumeIntelligenceAgent()

    single_parsed = await agent.extract(split_into_sections(single_raw), single_raw)
    assert len(single_parsed.education) == 1
    assert single_parsed.education[0].institution == "Katihar Engineering College"
    assert single_parsed.education[0].degree == "B.Tech"
    assert single_parsed.education[0].field_of_study == "Computer Science and Engineering"
    assert single_parsed.education[0].university == "Bihar Engineering University"
    assert single_parsed.education[0].cgpa == "8.8/10"

    consec_parsed = await agent.extract(split_into_sections(consecutive_raw), consecutive_raw)
    assert len(consec_parsed.education) == 2
    assert consec_parsed.education[0].institution == "Katihar Engineering College"
    assert consec_parsed.education[0].university == "Bihar Engineering University"
    assert consec_parsed.education[1].institution == "Central Public School"
    assert consec_parsed.education[1].degree == "Class XII"
    assert consec_parsed.education[1].graduation_year == 2023


@pytest.mark.asyncio
async def test_certification_exam_code_preserved_in_name() -> None:
    raw = "\n".join(
        [
            "CERTIFICATIONS",
            "• AWS Certified Solutions Architect (SAA-C03) (2024)",
            "• Machine Learning Specialization (Coursera) (2024)",
        ]
    )
    parsed = await ResumeIntelligenceAgent().extract(split_into_sections(raw), raw)
    assert len(parsed.certifications) == 2
    aws_cert = parsed.certifications[0]
    assert "AWS Certified Solutions Architect" in aws_cert.name
    assert "SAA-C03" in aws_cert.name
    assert aws_cert.year == "2024"
    assert aws_cert.issuer is None
    assert parsed.certifications[1].issuer == "Coursera"


def test_rag_chunker_preserves_oversized_single_line_without_truncation() -> None:
    words = [f"token{i}" for i in range(180)]
    long_line = " ".join(words)
    raw = f"PROJECTS\nLong Project\n- {long_line}"
    sections = split_into_sections(raw)
    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1, max_chars=220)
    assert len(chunks) >= 3
    reconstructed = " ".join(chunk.content for chunk in chunks)
    for token in words:
        assert token in reconstructed


@pytest.mark.asyncio
async def test_c_language_matching_excludes_cpp_csharp_and_cs_degree() -> None:
    agent = ResumeIntelligenceAgent()

    cpp_only = "\n".join(
        [
            "EDUCATION",
            "Institute of Tech | B.Tech in C.S. | 2026",
            "SKILLS",
            "Python, C++, C#, PostgreSQL",
        ]
    )
    parsed_cpp = await agent.extract(split_into_sections(cpp_only), cpp_only)
    assert "C++" in parsed_cpp.programming_languages
    assert "C#" in parsed_cpp.programming_languages
    assert "C" not in parsed_cpp.programming_languages

    with_c = "\n".join(
        [
            "SKILLS",
            "C, C++, Python",
        ]
    )
    parsed_c = await agent.extract(split_into_sections(with_c), with_c)
    assert "C" in parsed_c.programming_languages
    assert "C++" in parsed_c.programming_languages


@pytest.mark.asyncio
async def test_achievement_title_and_descriptive_bullets_remain_grouped() -> None:
    raw = "\n".join(
        [
            "ACHIEVEMENTS",
            "Winner, National FinTech Hackathon (2024)",
            "- Built an AI fraud triage engine in 24 hours",
            "- Ranked 1st out of 120 competing teams",
            "• Finalist, Open Source Cloud Award",
            "  ◦ Selected top 5 nationwide for distributed storage contribution",
            "• Recipient, Merit Scholarship 2023",
        ]
    )
    parsed = await ResumeIntelligenceAgent().extract(split_into_sections(raw), raw)
    assert len(parsed.achievements) == 3
    assert parsed.achievements[0].title == "Winner, National FinTech Hackathon (2024)"
    assert parsed.achievements[0].description is not None
    assert "Built an AI fraud triage engine in 24 hours" in parsed.achievements[0].description
    assert "Ranked 1st out of 120 competing teams" in parsed.achievements[0].description
    assert parsed.achievements[1].title == "Finalist, Open Source Cloud Award"
    assert (
        parsed.achievements[1].description
        == "Selected top 5 nationwide for distributed storage contribution"
    )
    assert parsed.achievements[2].title == "Recipient, Merit Scholarship 2023"


def test_descriptive_project_and_skill_headings_preserve_original_and_reject_prose() -> None:
    for heading in (
        "0-TO-1 PRODUCT & SYSTEMS PROJECTS",
        "PRODUCT & TECHNICAL PROJECTS",
        "SELECTED AI & ENGINEERING PROJECTS",
    ):
        raw = "\n".join(
            [
                heading,
                "PulseWatch",
                "Tech Stack: Python, FastAPI",
                "- Built distributed alerting pipeline.",
            ]
        )
        sections = split_into_sections(raw)
        assert len(sections) == 1
        assert sections[0].canonical_name == "projects"
        assert sections[0].original_heading == heading

    skills_raw = "\n".join(
        [
            "PRODUCT & TECHNICAL SKILLS",
            "Python, FastAPI, PostgreSQL, React",
        ]
    )
    skill_sections = split_into_sections(skills_raw)
    assert len(skill_sections) == 1
    assert skill_sections[0].canonical_name == "skills"
    assert skill_sections[0].original_heading == "PRODUCT & TECHNICAL SKILLS"

    # Prose sentences containing "projects" or "skills" must not be treated as headings.
    prose_raw = "\n".join(
        [
            "SUMMARY",
            "Worked on several distributed systems projects across backend services.",
            "Applying software engineering skills to solve real latency problems.",
        ]
    )
    prose_sections = split_into_sections(prose_raw)
    assert [s.canonical_name for s in prose_sections] == ["summary"]


@pytest.mark.asyncio
async def test_embedded_projects_inside_experience_are_segmented_with_project_chunks() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Intern, Nimbus Labs",
            "May 2026 – Jul 2026",
            "- Developed REST endpoints and automated test suites.",
            "",
            "PharmaGuard — AI Medication Safety Platform",
            "Focus: Drug interaction triage and clinical summarization",
            "Tech Stack: Python, FastAPI, PostgreSQL",
            "GitHub: https://github.com/example/pharmaguard",
            "- Built deterministic interaction checks.",
            "- Implemented PDF summary generation.",
            "",
            "Resume Analyzer",
            "Tech Stack: React, TypeScript",
            "- Built real-time parser diagnostics view.",
        ]
    )
    sections = split_into_sections(raw)
    exp_sections = [s for s in sections if s.canonical_name in {"experience", "internships"}]
    proj_sections = [s for s in sections if s.canonical_name == "projects"]
    assert len(exp_sections) == 1
    assert len(proj_sections) == 1
    assert "PharmaGuard" not in exp_sections[0].content
    assert "Resume Analyzer" not in exp_sections[0].content

    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert parsed.experience == []
    assert len(parsed.internship_experience) == 1
    assert parsed.internship_experience[0].company == "Nimbus Labs"
    assert [p.name for p in parsed.projects] == [
        "PharmaGuard — AI Medication Safety Platform",
        "Resume Analyzer",
    ]
    assert "Drug interaction triage" in (parsed.projects[0].description or "")

    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1)
    proj_chunks = [c for c in chunks if c.section_name == "projects"]
    assert len(proj_chunks) == 2
    assert proj_chunks[0].chunk_metadata["project_title"] == (
        "PharmaGuard — AI Medication Safety Platform"
    )
    assert proj_chunks[0].chunk_metadata["project_index"] == 0
    assert proj_chunks[1].chunk_metadata["project_title"] == "Resume Analyzer"
    assert proj_chunks[1].chunk_metadata["project_index"] == 1


@pytest.mark.asyncio
async def test_comma_and_at_separated_role_company_headers() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Intern, Nimbus Labs",
            "May 2026 – Jul 2026",
            "Developed API services and automated tests.",
            "",
            "Software Engineer at Apex Systems",
            "Jan 2025 – Present",
            "- Designed resilient background workers.",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert len(parsed.internship_experience) == 1
    intern = parsed.internship_experience[0]
    assert intern.role == "Backend Intern"
    assert intern.company == "Nimbus Labs"
    assert intern.location is None
    assert intern.start_date == "May 2026"
    assert intern.end_date == "Jul 2026"

    assert len(parsed.experience) == 1
    emp = parsed.experience[0]
    assert emp.role == "Software Engineer"
    assert emp.company == "Apex Systems"
    assert emp.location is None
    assert emp.start_date == "Jan 2025"
    assert emp.end_date == "Present"


@pytest.mark.asyncio
async def test_bachelor_of_technology_comma_field_and_combined_college_university() -> None:
    raw = "\n".join(
        [
            "EDUCATION",
            "Bachelor of Technology, Computer Science and Engineering",
            "Expected 2027",
            "North Valley Engineering College, State Technical University",
            "CGPA: 8.8 / 10",
            "",
            "Bachelor of Engineering in Mechanical Engineering",
            "Apex Institute of Engineering",
            "Metropolitan University",
            "2023",
            "",
            "M.Tech in Computer Science",
            "Central Tech Institute | 2025",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert len(parsed.education) == 3

    edu0 = parsed.education[0]
    assert edu0.degree == "Bachelor of Technology"
    assert edu0.field_of_study == "Computer Science and Engineering"
    assert edu0.institution == "North Valley Engineering College"
    assert edu0.university == "State Technical University"
    assert edu0.graduation_year == 2027
    assert edu0.cgpa == "8.8 / 10"

    edu1 = parsed.education[1]
    assert edu1.degree == "Bachelor of Engineering"
    assert edu1.field_of_study == "Mechanical Engineering"
    assert edu1.institution == "Apex Institute of Engineering"
    assert edu1.university == "Metropolitan University"
    assert edu1.graduation_year == 2023

    edu2 = parsed.education[2]
    assert edu2.degree == "M.Tech"
    assert edu2.field_of_study == "Computer Science"
    assert edu2.institution == "Central Tech Institute"
    assert edu2.graduation_year == 2025


@pytest.mark.asyncio
async def test_combined_inline_labels_multi_certs_leadership_and_achievements() -> None:
    raw = "\n".join(
        [
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "Leadership: Training and Placement Coordinator, North Valley College",
            (
                "Certifications & Awards: Cloud Computing Certificate | Power BI Certification | "
                "Oracle AI Foundations"
            ),
            "Rank 1 Winner, Campus Innovation Quiz",
            "Student Ambassador, Technology Community",
            "Machine Learning Specialization | Coursera | 2024",
            "AWS Certified Developer (DVA-C02) (2025)",
            "Regular participant in open civic workshops",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)

    assert len(parsed.leadership) == 2
    assert parsed.leadership[0].role == "Training and Placement Coordinator"
    assert parsed.leadership[0].organization == "North Valley College"
    assert parsed.leadership[1].role == "Student Ambassador"
    assert parsed.leadership[1].organization == "Technology Community"

    assert len(parsed.certifications) == 5
    cert_names = [c.name for c in parsed.certifications]
    assert cert_names[:3] == [
        "Cloud Computing Certificate",
        "Power BI Certification",
        "Oracle AI Foundations",
    ]
    assert parsed.certifications[3].name == "Machine Learning Specialization"
    assert parsed.certifications[3].issuer == "Coursera"
    assert parsed.certifications[3].year == "2024"
    assert "DVA-C02" in parsed.certifications[4].name
    assert parsed.certifications[4].issuer is None
    assert parsed.certifications[4].year == "2025"

    assert len(parsed.achievements) == 1
    assert "Rank 1 Winner" in parsed.achievements[0].title

    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1)
    chunk_by_sec = {c.section_name: c.content for c in chunks}
    assert "certifications" in chunk_by_sec
    assert "leadership" in chunk_by_sec
    assert "achievements" in chunk_by_sec
    assert "general" in chunk_by_sec
    assert "Student Ambassador" not in chunk_by_sec["certifications"]
    assert "Training and Placement Coordinator" not in chunk_by_sec["certifications"]
    assert "open civic workshops" in chunk_by_sec["general"]


@pytest.mark.asyncio
async def test_header_location_extracted_without_fabricating_social_urls() -> None:
    raw = "\n".join(
        [
            "Kiran Mehta",
            "Katihar, Bihar, India | kiran.mehta@example.com | +91-9876543210 | LinkedIn | GitHub",
            "SUMMARY",
            "Software engineer focused on Python backend systems.",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert parsed.candidate_name == "Kiran Mehta"
    assert parsed.contact_details.location == "Katihar, Bihar, India"
    assert parsed.contact_details.email == "kiran.mehta@example.com"
    assert parsed.contact_details.linkedin is None
    assert parsed.contact_details.github is None
    assert parsed.contact_details.portfolio is None


@pytest.mark.asyncio
async def test_profile_sync_preserves_manual_data_and_deduplicates_multiple_uploads(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    headers = await _register_and_auth_headers(client, "safe-sync@example.com")

    # Curate location, portfolio link, education, projects, and certs manually first.
    put_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "location": "Bengaluru, India",
            "remote_preference": "remote",
            "contact_details": {
                "email": "safe-sync@example.com",
                "location": "Bengaluru, India",
                "portfolio": "https://example.dev/portfolio",
            },
            "education": [
                {
                    "institution": "Curated Institute of Technology",
                    "degree": "B.Tech",
                    "field_of_study": "Computer Science",
                    "graduation_year": 2026,
                }
            ],
            "certifications": [{"name": "Curated Security Certificate", "year": "2024"}],
        },
    )
    assert put_resp.status_code == 200

    # Upload resume #1 lacking location, education, and certifications.
    minimal_pdf = _build_pdf_from_lines(
        [
            "Kiran Mehta",
            "kiran.minimal@example.com",
            "0-TO-1 PRODUCT & SYSTEMS PROJECTS",
            "PulseGrid | Python, FastAPI",
            "- Built distributed health checks.",
            "LEADERSHIP",
            "- Student Ambassador, Open Tech Forum",
        ]
    )
    upload_1 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("minimal_v1.pdf", minimal_pdf, "application/pdf")},
    )
    assert upload_1.status_code == 201
    v1_data = upload_1.json()
    assert len(v1_data["parsed_data"]["leadership"]) == 1

    profile_after_1 = (await client.get("/api/v1/profile", headers=headers)).json()
    # Manually curated location, portfolio, education, and certifications must not be erased.
    assert profile_after_1["location"] == "Bengaluru, India"
    assert profile_after_1["remote_preference"] == "remote"
    assert profile_after_1["contact_details"]["portfolio"] == "https://example.dev/portfolio"
    assert profile_after_1["education"][0]["institution"] == "Curated Institute of Technology"
    assert profile_after_1["certifications"][0]["name"] == "Curated Security Certificate"
    assert len(profile_after_1["projects"]) == 1
    assert profile_after_1["projects"][0]["name"] == "PulseGrid"

    # Re-upload the same resume (plus a DOCX upload with the same project) -> no duplicates.
    doc = docx.Document()
    doc.add_paragraph("Kiran Mehta")
    doc.add_paragraph("kiran.minimal@example.com")
    doc.add_heading("PRODUCT & TECHNICAL PROJECTS", level=2)
    doc.add_paragraph("PulseGrid | Python, FastAPI")
    doc.add_paragraph("- Built distributed health checks.")
    doc.add_heading("PRODUCT & TECHNICAL SKILLS", level=2)
    doc.add_paragraph("Python, FastAPI, PostgreSQL")
    docx_buf = BytesIO()
    doc.save(docx_buf)

    upload_2 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "minimal_v2.docx",
                docx_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload_2.status_code == 201
    v2_id = UUID(upload_2.json()["id"])

    profile_after_2 = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len(profile_after_2["projects"]) == 1
    assert len(profile_after_2["education"]) == 1
    assert len(profile_after_2["certifications"]) == 1
    assert profile_after_2["programming_languages"].count("Python") == 1

    persisted_v2 = await db_session.scalar(select(Resume).where(Resume.id == v2_id))
    assert persisted_v2 is not None
    assert "PulseGrid" in (persisted_v2.raw_text or "")


@pytest.mark.asyncio
async def test_docx_and_pdf_v2_formats_end_to_end(client: AsyncClient) -> None:
    headers = await _register_and_auth_headers(client, "v2-formats@example.com")

    doc = docx.Document()
    doc.add_paragraph("Ananya Kulkarni")
    doc.add_paragraph("Katihar, Bihar, India | ananya@example.com | LinkedIn | GitHub")
    doc.add_heading("EDUCATION", level=2)
    doc.add_paragraph("Bachelor of Technology, Computer Science and Engineering")
    doc.add_paragraph("Expected 2027")
    doc.add_paragraph("North Valley Engineering College, State Technical University")
    doc.add_paragraph("CGPA: 8.8 / 10")
    doc.add_heading("EXPERIENCE", level=2)
    doc.add_paragraph("Backend Intern, Nimbus Labs")
    doc.add_paragraph("May 2026 – Jul 2026")
    doc.add_paragraph("Developed API services and automated tests.")
    doc.add_paragraph("PharmaGuard — Clinical QA Assistant")
    doc.add_paragraph("Focus: Safe drug lookup workflows")
    doc.add_paragraph("Tech Stack: Python, FastAPI, PostgreSQL")
    doc.add_heading("LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS", level=2)
    doc.add_paragraph("Leadership: Training and Placement Coordinator, North Valley College")
    doc.add_paragraph(
        "Certifications & Awards: Cloud Computing Certificate | Power BI Certification"
    )
    doc.add_paragraph("Rank 1 Winner, Campus Innovation Quiz")
    doc.add_paragraph("Student Ambassador, Technology Community")
    docx_buf = BytesIO()
    doc.save(docx_buf)

    upload_resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "ananya_v2.docx",
                docx_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert upload_resp.status_code == 201
    data = upload_resp.json()
    parsed = data["parsed_data"]

    assert parsed["contact_details"]["location"] == "Katihar, Bihar, India"
    assert parsed["contact_details"]["linkedin"] is None
    assert parsed["contact_details"]["github"] is None
    assert parsed["education"][0]["degree"] == "Bachelor of Technology"
    assert parsed["education"][0]["university"] == "State Technical University"
    assert len(parsed["internship_experience"]) == 1
    assert parsed["internship_experience"][0]["company"] == "Nimbus Labs"
    assert len(parsed["projects"]) == 1
    assert parsed["projects"][0]["name"] == "PharmaGuard — Clinical QA Assistant"
    assert len(parsed["certifications"]) == 2
    assert len(parsed["achievements"]) == 1
    assert len(parsed["leadership"]) == 2

    chunk_sections = {c["section_name"] for c in data["chunks"]}
    assert {
        "education",
        "experience",
        "projects",
        "certifications",
        "achievements",
        "leadership",
    }.issubset(chunk_sections)
    proj_chunk = next(c for c in data["chunks"] if c["section_name"] == "projects")
    assert proj_chunk["chunk_metadata"]["project_title"] == "PharmaGuard — Clinical QA Assistant"
    assert proj_chunk["chunk_metadata"]["project_index"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role_header", "company_line"),
    [
        ("Co-Founder & CTO", "Acme Innovations"),
        ("Member of Technical Staff", "Nimbus Cloud Corp"),
        ("Teaching Assistant", "Department of Computer Science"),
        ("Research Fellow", "Applied AI Lab"),
        ("Product Designer", "Craft Studio Systems"),
    ],
)
async def test_non_standard_employment_titles_with_tech_stack_remain_employment(
    role_header: str,
    company_line: str,
) -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            role_header,
            company_line,
            "May 2024 – Present",
            "Tech Stack: Python, FastAPI, PostgreSQL",
            "- Led product architecture and engineering delivery.",
        ]
    )
    sections = split_into_sections(raw)
    assert [s.canonical_name for s in sections] == ["experience"]
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert parsed.projects == []
    assert len(parsed.experience) == 1
    assert parsed.experience[0].company == company_line
    assert parsed.experience[0].role == role_header


@pytest.mark.asyncio
async def test_lead_management_crm_and_adjacent_projects_carved_without_blanks() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Data Analyst Intern",
            "Nimbus Labs",
            "May 2025 – July 2025",
            "Built internal reporting dashboards.",
            "Lead Management CRM",
            "Focus: Sales workflow automation",
            "Tech Stack: Python, React, PostgreSQL",
            "- Built lead tracking and reporting features.",
            "Resume Analyzer",
            "Tech Stack: TypeScript, FastAPI",
            "- Built automated section parser.",
        ]
    )
    sections = split_into_sections(raw)
    proj_sections = [s for s in sections if s.canonical_name == "projects"]
    assert len(proj_sections) == 1

    parsed = await ResumeIntelligenceAgent().extract(sections, raw)
    assert parsed.experience == []
    assert len(parsed.internship_experience) == 1
    assert parsed.internship_experience[0].company == "Nimbus Labs"
    assert [p.name for p in parsed.projects] == ["Lead Management CRM", "Resume Analyzer"]
    assert "Sales workflow automation" in (parsed.projects[0].description or "")


@pytest.mark.asyncio
async def test_reupload_reconciles_stale_extractions_normalizes_dates_and_keeps_manual(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    from app.models.candidate_profile import CandidateProfile

    headers = await _register_and_auth_headers(client, "reconcile-v2@example.com")

    # Save a manual profile with an internship lacking start_date plus manual education.
    put_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "education": [
                {
                    "institution": "Manual Academy",
                    "degree": "Diploma",
                    "field_of_study": "Systems",
                    "graduation_year": 2022,
                }
            ],
            "internship_experience": [
                {
                    "company": "Nimbus Labs",
                    "role": "Backend Intern",
                    "start_date": None,
                    "is_internship": True,
                    "employment_type": "internship",
                    "bullets": ["Curated manual bullet"],
                }
            ],
        },
    )
    assert put_resp.status_code == 200

    # Simulate stale, mis-extracted resume-provenance entries left behind by an older parser.
    profile_row = await db_session.scalar(select(CandidateProfile))
    assert profile_row is not None
    profile_row.education = [
        *profile_row.education,
        {
            "institution": "Expected 2027",
            "degree": "Bachelor",
            "field_of_study": "Technology",
            "evidence_text": "Bachelor of Technology, CSE\nExpected 2027",
            "source_section": "EDUCATION",
            "sync_source": "resume",
        },
    ]
    profile_row.experience = [
        {
            "company": "PharmaGuard — Clinical QA",
            "role": None,
            "is_internship": False,
            "evidence_text": "PharmaGuard — Clinical QA",
            "source_section": "EXPERIENCE",
            "sync_source": "resume",
        }
    ]
    profile_row.certifications = [
        {
            "name": "Leadership: Mangled Old Cert String",
            "evidence_text": "Leadership: ...",
            "source_section": "EDUCATION",
        }
    ]
    await db_session.commit()

    # Upload corrected PDF resume (with May 2026 start_date for Nimbus Labs and clean sections).
    corrected_pdf = _build_pdf_from_lines(
        [
            "Kiran Mehta",
            "Katihar, Bihar, India | kiran.reconcile@example.com",
            "EDUCATION",
            "Bachelor of Technology, Computer Science and Engineering",
            "North Valley Engineering College, State Technical University",
            "Expected 2027 | CGPA: 8.8 / 10",
            "EXPERIENCE",
            "Backend Intern, Nimbus Labs",
            "May 2026 – July 2026",
            "- Developed REST APIs.",
            "PharmaGuard — Clinical QA",
            "Focus: Medication interaction triage",
            "Tech Stack: Python, FastAPI",
            "- Built triage workflows.",
            "CERTIFICATIONS",
            "SQL Basics | Docker Essentials | Kubernetes Intro",
        ]
    )
    up1 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("corrected_v1.pdf", corrected_pdf, "application/pdf")},
    )
    assert up1.status_code == 201
    r1 = up1.json()

    # Upload a second PDF using YYYY-MM start date to confirm date normalization + no dupes.
    corrected_pdf_v2 = _build_pdf_from_lines(
        [
            "Kiran Mehta",
            "kiran.reconcile@example.com",
            "EDUCATION",
            "Bachelor of Technology, Computer Science and Engineering",
            "North Valley Engineering College, State Technical University",
            "Expected 2027 | CGPA: 8.8 / 10",
            "INTERNSHIPS",
            "Backend Intern | Nimbus Labs | 2026-05 – 2026-07",
            "- Developed REST APIs.",
            "PROJECTS",
            "PharmaGuard — Clinical QA",
            "Tech Stack: Python, FastAPI",
            "- Built triage workflows.",
            "CERTIFICATIONS",
            "SQL Basics | Docker Essentials | Kubernetes Intro",
        ]
    )
    up2 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("corrected_v2.pdf", corrected_pdf_v2, "application/pdf")},
    )
    assert up2.status_code == 201
    r2 = up2.json()

    profile = (await client.get("/api/v1/profile", headers=headers)).json()
    # Stale "Expected 2027" education, stale "PharmaGuard" experience, and mangled cert are gone.
    edu_insts = [e["institution"] for e in profile["education"]]
    assert "Expected 2027" not in edu_insts
    assert "Manual Academy" in edu_insts
    assert "North Valley Engineering College" in edu_insts
    assert len(profile["education"]) == 2
    assert profile["experience"] == []

    # Nimbus Labs matched missing start_date -> May 2026 -> 2026-05 without creating duplicates.
    assert len(profile["internship_experience"]) == 1
    assert profile["internship_experience"][0]["company"] == "Nimbus Labs"
    assert profile["internship_experience"][0]["start_date"] == "May 2026"
    assert profile["internship_experience"][0]["bullets"] == ["Curated manual bullet"]

    assert [c["name"] for c in profile["certifications"]] == [
        "SQL Basics",
        "Docker Essentials",
        "Kubernetes Intro",
    ]
    assert len(profile["projects"]) == 1
    assert r1["id"] != r2["id"]
    # Each version retains its own independent parsed_data.
    v1_detail = (await client.get(f"/api/v1/resumes/{r1['id']}", headers=headers)).json()
    assert v1_detail["parsed_data"]["contact_details"]["location"] == "Katihar, Bihar, India"


@pytest.mark.asyncio
async def test_generic_pipe_and_semicolon_certs_plus_exam_code_with_year() -> None:
    raw = "\n".join(
        [
            "CERTIFICATIONS",
            "SQL Basics | Docker Essentials | Kubernetes Intro",
            "Git Foundations; CI/CD Pipelines; Cloud Security",
            "AWS Certified Developer (DVA-C02, 2025)",
            "Machine Learning Specialization | Coursera | 2024",
        ]
    )
    parsed = await ResumeIntelligenceAgent().extract(split_into_sections(raw), raw)
    assert len(parsed.certifications) == 8
    assert [c.name for c in parsed.certifications[:6]] == [
        "SQL Basics",
        "Docker Essentials",
        "Kubernetes Intro",
        "Git Foundations",
        "CI/CD Pipelines",
        "Cloud Security",
    ]
    assert parsed.certifications[6].name == "AWS Certified Developer (DVA-C02)"
    assert parsed.certifications[6].year == "2025"
    assert parsed.certifications[6].issuer is None
    assert parsed.certifications[7].name == "Machine Learning Specialization"
    assert parsed.certifications[7].issuer == "Coursera"
    assert parsed.certifications[7].year == "2024"


@pytest.mark.asyncio
async def test_inline_leadership_label_retains_sub_bullets_without_leaking_to_general() -> None:
    raw = "\n".join(
        [
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "Leadership: Training and Placement Coordinator, North Valley College",
            "- Coordinated campus recruitment drives.",
            "- Managed employer communication.",
            "",
            "Certifications & Awards: Cloud Computing Certificate | Power BI Certification",
            "",
            "Rank 1 Winner, Campus Innovation Quiz",
        ]
    )
    sections = split_into_sections(raw)
    assert all(s.canonical_name != "general" for s in sections)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)

    assert len(parsed.leadership) == 1
    lead = parsed.leadership[0]
    assert lead.role == "Training and Placement Coordinator"
    assert lead.organization == "North Valley College"
    assert lead.bullets == [
        "Coordinated campus recruitment drives.",
        "Managed employer communication.",
    ]
    assert [c.name for c in parsed.certifications] == [
        "Cloud Computing Certificate",
        "Power BI Certification",
    ]
    assert len(parsed.achievements) == 1
    assert "Rank 1 Winner" in parsed.achievements[0].title


def test_descriptive_combined_headings_and_prose_sentence_rejection() -> None:
    skills_secs = split_into_sections("CORE ENGINEERING SKILLS & TOOLS\nPython, SQL")
    assert skills_secs[0].canonical_name == "skills"
    combined_secs = split_into_sections(
        "\n".join(
            [
                "INTERNSHIP & SELECTED AI PROJECTS",
                "• Backend Intern | Nimbus Labs | May 2025 – Jul 2025",
                "• PharmaGuard | Tech Stack: Python, FastAPI",
            ]
        )
    )
    assert {s.canonical_name for s in combined_secs} == {"internships", "projects"}

    # Ordinary prose lines (with and without trailing period) must remain inside summary.
    prose_raw = "\n".join(
        [
            "SUMMARY",
            "Delivered end-to-end cloud automation projects.",
            "Completed several engineering projects",
            "Supported product development for customers.",
            "Contributed to backend services.",
            "Built tools for internal engineering teams",
        ]
    )
    assert [s.canonical_name for s in split_into_sections(prose_raw)] == ["summary"]


@pytest.mark.asyncio
async def test_consecutive_degree_first_education_without_blanks_and_balanced_parens() -> None:
    raw = "\n".join(
        [
            "EDUCATION",
            "Bachelor of Technology, Computer Science and Engineering",
            "North Valley Engineering College, State Technical University",
            "CGPA: 8.8 / 10",
            "Class XII, Science",
            "Central Public School",
            "",
            "B.Tech in Computer Science (AI & ML)",
            "Horizon Tech University | 2026",
        ]
    )
    parsed = await ResumeIntelligenceAgent().extract(split_into_sections(raw), raw)
    assert len(parsed.education) == 3

    assert parsed.education[0].degree == "Bachelor of Technology"
    assert parsed.education[0].field_of_study == "Computer Science and Engineering"
    assert parsed.education[0].institution == "North Valley Engineering College"
    assert parsed.education[0].university == "State Technical University"
    assert parsed.education[0].cgpa == "8.8 / 10"

    assert parsed.education[1].degree == "Class XII"
    assert parsed.education[1].field_of_study == "Science"
    assert parsed.education[1].institution == "Central Public School"

    assert parsed.education[2].degree == "B.Tech"
    assert parsed.education[2].field_of_study == "Computer Science (AI & ML)"


@pytest.mark.asyncio
async def test_real_pdf_v2_layout_and_bounded_header_location(client: AsyncClient) -> None:
    headers = await _register_and_auth_headers(client, "v2-pdf-layout@example.com")

    # Resumes beginning directly with a section heading must not scan body text as location.
    body_only = "\n".join(
        [
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "Rank 1 Winner, Campus Innovation Quiz",
            "Katihar, Bihar, India",
        ]
    )
    no_header_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(body_only), body_only
    )
    assert no_header_parsed.contact_details.location is None

    pdf_bytes = _build_pdf_from_lines(
        [
            "Rohan Kulkarni",
            "Katihar, Bihar, India | rohan.v2@example.com | +91-9988776655 | LinkedIn | GitHub",
            "EDUCATION",
            "Bachelor of Technology, Computer Science and Engineering",
            "Expected 2027",
            "North Valley Engineering College, State Technical University",
            "CGPA: 8.8 / 10",
            "CORE ENGINEERING SKILLS & TOOLS",
            "Python, FastAPI, PostgreSQL, React, Docker",
            "EXPERIENCE",
            "Backend Intern, Nimbus Labs",
            "May 2026 – Jul 2026",
            "Developed API services and automated tests.",
            "Lead Management CRM",
            "Focus: Sales workflow automation",
            "Tech Stack: Python, React, PostgreSQL",
            "- Built lead tracking and reporting features.",
            "LEADERSHIP, CERTIFICATIONS & ACHIEVEMENTS",
            "Leadership: Training and Placement Coordinator, North Valley College",
            "- Coordinated campus recruitment drives.",
            (
                "Certifications & Awards: SQL Basics | Docker Essentials | "
                "AWS Certified Developer (DVA-C02, 2025)"
            ),
            "Rank 1 Winner, Campus Innovation Quiz",
        ]
    )

    resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("rohan_v2.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 201
    data = resp.json()
    parsed = data["parsed_data"]

    assert parsed["contact_details"]["location"] == "Katihar, Bihar, India"
    assert parsed["contact_details"]["linkedin"] is None
    assert parsed["contact_details"]["github"] is None
    assert parsed["education"][0]["degree"] == "Bachelor of Technology"
    assert parsed["education"][0]["university"] == "State Technical University"
    assert len(parsed["internship_experience"]) == 1
    assert parsed["internship_experience"][0]["company"] == "Nimbus Labs"
    assert parsed["experience"] == []
    assert [p["name"] for p in parsed["projects"]] == ["Lead Management CRM"]
    assert len(parsed["certifications"]) == 3
    assert parsed["certifications"][2]["name"] == "AWS Certified Developer (DVA-C02)"
    assert parsed["certifications"][2]["year"] == "2025"
    assert len(parsed["achievements"]) == 1
    assert len(parsed["leadership"]) == 1
    assert parsed["leadership"][0]["bullets"] == ["Coordinated campus recruitment drives."]

    proj_chunks = [c for c in data["chunks"] if c["section_name"] == "projects"]
    assert len(proj_chunks) == 1
    assert proj_chunks[0]["chunk_metadata"]["project_title"] == "Lead Management CRM"
    assert proj_chunks[0]["chunk_metadata"]["project_index"] == 0


def test_v22_project_vs_employment_classification_and_consecutive_projects() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Co-Founder & CTO",
            "Acme Innovations",
            "May 2024 – Present",
            "Tech Stack: Python, FastAPI, PostgreSQL",
            "- Led platform engineering and system architecture.",
            "",
            "Product Designer",
            "Focus: Design systems for mobile onboarding",
            "Created accessible component libraries.",
            "",
            "Member of Technical Staff",
            "Horizon Compute",
            "Tech Stack: Go, Kubernetes",
            "- Built distributed worker scheduling.",
            "",
            "Teaching Assistant",
            "CS201 Algorithms | Jan 2025 – May 2025",
            "- Conducted weekly recitation labs.",
            "",
            "Research Fellow",
            "Applied AI Lab | Jun 2024 – Dec 2024",
            "- Evaluated neural retrieval benchmarks.",
            "",
            "Data Analyst Intern",
            "Nimbus Labs",
            "May 2025 – Jul 2025",
            "- Automated analytics reporting pipelines.",
            "",
            "Lead Management CRM",
            "Jan 2025 – Mar 2025",
            "Tech Stack: Python, React, PostgreSQL",
            "- Built lead tracking and conversion workflows.",
            "Data Analyst Copilot",
            "Feb 2025 – Apr 2025",
            "Tech Stack: Python, SQL, Streamlit",
            "- Built natural-language SQL generation assistant.",
            "Cloud Architect Simulator",
            "Tech Stack: AWS, Terraform",
            "- Simulated cost and failover topologies.",
            "Team Lead Planner",
            "Focus: Sprint capacity forecasting",
            "- Built workload balancing heuristics.",
        ]
    )

    sections = split_into_sections(raw)
    exp_sections = [s for s in sections if s.canonical_name in {"experience", "internships"}]
    proj_sections = [s for s in sections if s.canonical_name == "projects"]
    assert exp_sections
    assert proj_sections
    exp_blob = "\n".join(s.content for s in exp_sections)
    proj_blob = "\n".join(s.content for s in proj_sections)

    for real_role in (
        "Co-Founder & CTO",
        "Product Designer",
        "Member of Technical Staff",
        "Teaching Assistant",
        "Research Fellow",
        "Data Analyst Intern",
    ):
        assert real_role in exp_blob
        assert real_role not in proj_blob

    for proj_name in (
        "Lead Management CRM",
        "Data Analyst Copilot",
        "Cloud Architect Simulator",
        "Team Lead Planner",
    ):
        assert proj_name in proj_blob
        assert proj_name not in exp_blob

    agent = ResumeIntelligenceAgent()
    extracted = agent._heuristic_extract(sections, raw)

    exp_roles = {e.role for e in extracted.experience}
    assert {
        "Co-Founder & CTO",
        "Product Designer",
        "Member of Technical Staff",
        "Teaching Assistant",
        "Research Fellow",
    }.issubset(exp_roles)
    assert [i.role for i in extracted.internship_experience] == ["Data Analyst Intern"]

    proj_names = [p.name for p in extracted.projects]
    assert proj_names == [
        "Lead Management CRM",
        "Data Analyst Copilot",
        "Cloud Architect Simulator",
        "Team Lead Planner",
    ]
    for non_emp in (
        "Lead Management CRM",
        "Data Analyst Copilot",
        "Cloud Architect Simulator",
        "Team Lead Planner",
    ):
        assert not any(
            non_emp in (e.role or "") or non_emp in e.company for e in extracted.experience
        )
        assert not any(
            non_emp in (e.role or "") or non_emp in e.company
            for e in extracted.internship_experience
        )

    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1)
    proj_chunks = [c for c in chunks if c.section_name == "projects"]
    assert [c.chunk_metadata.get("project_title") for c in proj_chunks] == [
        "Lead Management CRM",
        "Data Analyst Copilot",
        "Cloud Architect Simulator",
        "Team Lead Planner",
    ]
    assert [c.chunk_metadata.get("project_index") for c in proj_chunks] == [0, 1, 2, 3]


def test_v22_location_never_extracted_from_headingless_body_text() -> None:
    headingless_raw = "\n".join(
        [
            "Rohan Verma",
            "Built in Patna, Bihar, India",
            "Worked on scalable distributed cloud pipelines for financial telemetry.",
            "Designed microservices using Python and FastAPI.",
        ]
    )
    sections = split_into_sections(headingless_raw)
    agent = ResumeIntelligenceAgent()
    extracted = agent._heuristic_extract(sections, headingless_raw)
    assert extracted.contact_details.location is None

    valid_header_raw = "\n".join(
        [
            "Priya Nair",
            "Patna, Bihar, India | priya.nair@example.com | +91-9876543210",
            "SUMMARY",
            "Backend engineer building APIs.",
        ]
    )
    valid_sections = split_into_sections(valid_header_raw)
    valid_extracted = agent._heuristic_extract(valid_sections, valid_header_raw)
    assert valid_extracted.contact_details.location == "Patna, Bihar, India"


def test_v22_one_line_comma_employment_semicolon_certs_and_building_tools_non_heading() -> None:
    raw = "\n".join(
        [
            "SUMMARY",
            "Backend engineer focusing on reliability.",
            "Building tools",
            "- Built internal CLI helpers for release engineers.",
            "",
            "EXPERIENCE",
            "Product Designer, Craft Studio Systems",
            "Jan 2024 – Dec 2024",
            "- Redesigned onboarding flows.",
            "",
            "Research Fellow, Applied AI Lab",
            "Jun 2023 – Dec 2023",
            "- Built evaluation harnesses.",
            "",
            "CERTIFICATIONS",
            "Machine Learning Specialization; Coursera; 2024",
            "Git Foundations; CI/CD Pipelines; Cloud Security",
        ]
    )
    sections = split_into_sections(raw)
    section_names = [s.canonical_name for s in sections]
    assert "skills" not in section_names
    assert not any((s.original_heading or "").lower() == "building tools" for s in sections)

    agent = ResumeIntelligenceAgent()
    extracted = agent._heuristic_extract(sections, raw)
    pairs = {(e.role, e.company) for e in extracted.experience}
    assert ("Product Designer", "Craft Studio Systems") in pairs
    assert ("Research Fellow", "Applied AI Lab") in pairs

    assert len(extracted.certifications) == 4
    ml_cert = extracted.certifications[0]
    assert ml_cert.name == "Machine Learning Specialization"
    assert ml_cert.issuer == "Coursera"
    assert ml_cert.year == "2024"
    assert [c.name for c in extracted.certifications[1:]] == [
        "Git Foundations",
        "CI/CD Pipelines",
        "Cloud Security",
    ]


@pytest.mark.asyncio
async def test_v22_user_override_and_skill_reconciliation_end_to_end(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v22-override@example.com")

    # Pre-seed an old unknown-origin skill and legacy partial-evidence education item on profile.
    user_row = (
        await db_session.execute(select(User).where(User.email == "v22-override@example.com"))
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one_or_none()
    if profile_row is None:
        resp_init = await client.get("/api/v1/profile", headers=headers)
        assert resp_init.status_code == 200
        profile_row = (
            await db_session.execute(
                select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
            )
        ).scalar_one()
    profile_row.programming_languages = ["Haskell"]
    profile_row.skills = ["Haskell"]
    profile_row.education = [
        {
            "institution": "Old Partial Evidence Institute",
            "degree": "B.Sc",
            "field_of_study": "Physics",
            "graduation_year": 2022,
            "evidence_text": "B.Sc in Physics, Old Partial Evidence Institute",
            "source_section": "EDUCATION",
        }
    ]
    await db_session.commit()

    # Upload Resume A with 2 experiences and skills Python, C, Flask.
    resume_a = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer, Acme Labs",
        "Jan 2024 – Dec 2024",
        "- Built payment APIs.",
        "",
        "Junior Developer, Beta Wrong Name",
        "Jun 2023 – Dec 2023",
        "- Maintained microservices.",
        "",
        "SKILLS",
        "Languages: Python, C",
        "Frameworks: Flask",
        "",
        "EDUCATION",
        "Bachelor of Technology, Computer Science",
        "North Valley College",
        "Expected 2027",
    ]:
        resume_a.add_paragraph(ln)
    buf_a = BytesIO()
    resume_a.save(buf_a)

    up_a = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "resume_a.docx",
                buf_a.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_a.status_code == 201
    resume_a_id = up_a.json()["id"]

    prof_after_a = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len(prof_after_a["experience"]) == 2
    assert prof_after_a["experience"][0]["sync_source"] == "resume"
    assert prof_after_a["experience"][1]["sync_source"] == "resume"
    # Legacy partial-evidence education (no source_resume_id) is replaced by Resume A.
    assert [e["institution"] for e in prof_after_a["education"]] == ["North Valley College"]

    # User edits ONLY experience[0] and adds manual language Rust; leaves experience[1] untouched.
    edited_exp = [dict(prof_after_a["experience"][0]), dict(prof_after_a["experience"][1])]
    edited_exp[0]["role"] = "Senior Backend Engineer (User Verified)"
    edited_exp[0]["company"] = "Acme Cloud Holdings"

    put_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "experience": edited_exp,
            "programming_languages": [*prof_after_a["programming_languages"], "Rust"],
        },
    )
    assert put_resp.status_code == 200
    after_edit = put_resp.json()
    assert after_edit["experience"][0]["sync_source"] == "manual_override"
    assert after_edit["experience"][0]["source_resume_id"] == resume_a_id
    # Untouched second extracted item must remain "resume", NOT become "manual_override"!
    assert after_edit["experience"][1]["sync_source"] == "resume"

    # Upload corrected Resume B: updates role #2, drops C and Flask, adds Go and FastAPI.
    resume_b = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer, Acme Labs",
        "Jan 2024 – Dec 2024",
        "- Built payment APIs.",
        "",
        "Junior Developer, Beta Systems Fixed",
        "Jun 2023 – Dec 2023",
        "- Maintained microservices.",
        "",
        "SKILLS",
        "Languages: Python, Go",
        "Frameworks: FastAPI",
        "",
        "EDUCATION",
        "Bachelor of Technology, Computer Science",
        "North Valley College",
        "Expected 2027",
    ]:
        resume_b.add_paragraph(ln)
    buf_b = BytesIO()
    resume_b.save(buf_b)

    up_b = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "resume_b.docx",
                buf_b.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_b.status_code == 201
    resume_b_data = up_b.json()

    final_prof = (await client.get("/api/v1/profile", headers=headers)).json()
    # User-edited record survived without duplicate!
    exp_roles = [e["role"] for e in final_prof["experience"]]
    exp_companies = [e["company"] for e in final_prof["experience"]]
    assert len(final_prof["experience"]) == 2
    assert "Senior Backend Engineer (User Verified)" in exp_roles
    assert "Acme Cloud Holdings" in exp_companies
    # Unrelated second record reconciled to corrected Beta Systems Fixed.
    assert "Beta Systems Fixed" in exp_companies
    assert "Beta Wrong Name" not in exp_companies

    # Skill reconciliation: dropped resume skills removed; manual and unknown preserved.
    langs = final_prof["programming_languages"]
    assert "Python" in langs
    assert "Go" in langs
    assert "Rust" in langs
    assert "Haskell" in langs
    assert "C" not in langs
    assert len([x for x in langs if x.lower() == "python"]) == 1

    fws = final_prof["frameworks"]
    assert "FastAPI" in fws
    assert "Flask" not in fws

    flat_skills = final_prof["skills"]
    assert {"Python", "Go", "Rust", "Haskell", "FastAPI"}.issubset(set(flat_skills))
    assert "C" not in flat_skills
    assert "Flask" not in flat_skills

    # Verify DOCX chunk canonical section_name and original_heading metadata.
    assert any(
        c["section_name"] == "experience"
        and c["chunk_metadata"].get("original_heading") == "EXPERIENCE"
        for c in resume_b_data["chunks"]
    )
    assert any(
        c["section_name"] == "skills"
        and c["chunk_metadata"].get("original_heading") == "SKILLS"
        for c in resume_b_data["chunks"]
    )


@pytest.mark.asyncio
async def test_v22_pdf_preserves_canonical_section_and_original_heading_metadata(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v22-pdf-meta@example.com")

    pdf_bytes = _build_pdf_from_lines(
        [
            "Samira Patel",
            "Pune, Maharashtra, India | samira@example.com",
            "PRODUCT & TECHNICAL SKILLS",
            "Languages: Python, TypeScript | Frameworks: FastAPI, React",
            "0-TO-1 PRODUCT & SYSTEMS PROJECTS",
            "Cloud Architect Simulator",
            "Tech Stack: AWS, Terraform",
            "- Simulated cost and failover models.",
        ]
    )
    resp = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("samira_meta.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 201
    chunks = resp.json()["chunks"]
    skills_chunks = [c for c in chunks if c["section_name"] == "skills"]
    proj_chunks = [c for c in chunks if c["section_name"] == "projects"]
    assert skills_chunks
    assert skills_chunks[0]["chunk_metadata"]["original_heading"] == "PRODUCT & TECHNICAL SKILLS"
    assert proj_chunks
    assert (
        proj_chunks[0]["chunk_metadata"]["original_heading"]
        == "0-TO-1 PRODUCT & SYSTEMS PROJECTS"
    )
    assert proj_chunks[0]["chunk_metadata"]["project_title"] == "Cloud Architect Simulator"


def test_v23_product_word_employment_titles_remain_employment_while_projects_carve() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Platform Engineer | Acme Cloud Corp | Jan 2024 – Dec 2024",
            "Tech Stack: Kubernetes, Go, Terraform",
            "- Engineered multi-region deployment infrastructure.",
            "",
            "CRM Analyst | Zenith Enterprise Solutions | Jun 2023 – Dec 2023",
            "Tech Stack: SQL, Salesforce, Python",
            "- Analyzed enterprise funnel conversion metrics.",
            "",
            "Dashboard Developer | PixelWorks Ltd. | Jan 2023 – May 2023",
            "Tech Stack: React, TypeScript, D3",
            "- Built executive telemetry interfaces.",
            "",
            "Platform Architect at Nova Systems",
            "Feb 2022 – Dec 2022",
            "Tech Stack: AWS, Kafka, Python",
            "- Designed event-driven platform architecture.",
            "",
            "Lead Management CRM",
            "Jan 2025 – Mar 2025",
            "Tech Stack: Python, React, PostgreSQL",
            "- Built lead scoring workflows.",
            "Data Analyst Copilot",
            "Feb 2025 – Apr 2025",
            "Tech Stack: Python, SQL, Streamlit",
            "- Built natural-language query generation assistant.",
            "Cloud Architect Simulator",
            "Mar 2025 – May 2025",
            "Tech Stack: AWS, Terraform",
            "- Simulated cost and resilience topologies.",
            "Team Lead Planner",
            "Apr 2025 – Jun 2025",
            "Tech Stack: TypeScript, Node.js",
            "- Built sprint allocation forecasting heuristics.",
        ]
    )

    sections = split_into_sections(raw)
    agent = ResumeIntelligenceAgent()
    extracted = agent._heuristic_extract(sections, raw)

    exp_pairs = {(e.role, e.company) for e in extracted.experience}
    assert ("Platform Engineer", "Acme Cloud Corp") in exp_pairs
    assert ("CRM Analyst", "Zenith Enterprise Solutions") in exp_pairs
    assert ("Dashboard Developer", "PixelWorks Ltd.") in exp_pairs
    assert ("Platform Architect", "Nova Systems") in exp_pairs
    assert len(extracted.experience) == 4

    assert [p.name for p in extracted.projects] == [
        "Lead Management CRM",
        "Data Analyst Copilot",
        "Cloud Architect Simulator",
        "Team Lead Planner",
    ]


def test_v23_location_extraction_strictly_header_and_contact_based() -> None:
    agent = ResumeIntelligenceAgent()

    # Negative case A: heading-less body prose
    raw_a = "\n".join(
        [
            "Rohan Verma",
            "Built in Patna, Bihar, India",
            "Worked on backend microservices using Python and FastAPI.",
        ]
    )
    ext_a = agent._heuristic_extract(split_into_sections(raw_a), raw_a)
    assert ext_a.contact_details.location is None

    # Negative case B: prose line before recognized heading
    raw_b = "\n".join(
        [
            "Ashutosh Raj",
            "Lives in Patna, Bihar, India",
            "Backend engineer building APIs.",
            "SKILLS",
            "Python",
        ]
    )
    ext_b = agent._heuristic_extract(split_into_sections(raw_b), raw_b)
    assert ext_b.contact_details.location is None

    # Negative case C: achievement/project action sentence before recognized heading
    raw_c = "\n".join(
        [
            "Neha Kapoor",
            "Developed an application in Bengaluru, India",
            "EXPERIENCE",
            "Software Engineer, CloudLabs",
        ]
    )
    ext_c = agent._heuristic_extract(split_into_sections(raw_c), raw_c)
    assert ext_c.contact_details.location is None

    # Positive case 1: delimited contact strip
    raw_pos1 = "\n".join(
        [
            "Priya Nair",
            "Patna, Bihar, India | priya.dev@example.com | +91-9876500001",
            "https://linkedin.com/in/priya-dev | https://github.com/priya-dev",
            "SKILLS",
            "Python",
        ]
    )
    ext_pos1 = agent._heuristic_extract(split_into_sections(raw_pos1), raw_pos1)
    assert ext_pos1.contact_details.location == "Patna, Bihar, India"
    assert ext_pos1.contact_details.email == "priya.dev@example.com"
    assert ext_pos1.contact_details.phone is not None

    # Positive case 2: explicit Location: header line
    raw_pos2 = "\n".join(
        [
            "Priya Nair",
            "Location: Patna, Bihar, India",
            "priya.dev@example.com",
            "SKILLS",
            "Python",
        ]
    )
    ext_pos2 = agent._heuristic_extract(split_into_sections(raw_pos2), raw_pos2)
    assert ext_pos2.contact_details.location == "Patna, Bihar, India"
    assert ext_pos2.contact_details.email == "priya.dev@example.com"


@pytest.mark.asyncio
async def test_v23_durable_manual_override_survives_edited_fields_and_changed_evidence(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v23-durable-override@example.com")

    # Seed unknown-provenance certification on profile before any resume uploads.
    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(
            select(User).where(User.email == "v23-durable-override@example.com")
        )
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()
    profile_row.certifications = [
        {"name": "Legacy Unknown Cert", "issuer": "ClassicOrg", "year": "2020"}
    ]
    await db_session.commit()

    # Upload Resume A with 2 experiences and 1 project.
    doc_a = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer | Acme Labs | Jan 2024 – Dec 2024",
        "- Built distributed APIs.",
        "",
        "Junior Developer | Beta Old Corp | Jun 2022 – Dec 2023",
        "- Supported legacy endpoints.",
        "",
        "PROJECTS",
        "Signal Tracker",
        "Tech Stack: Python, Redis",
        "- Built metrics collector.",
    ]:
        doc_a.add_paragraph(ln)
    buf_a = BytesIO()
    doc_a.save(buf_a)

    up_a = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "res_a.docx",
                buf_a.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_a.status_code == 201
    res_a_id = up_a.json()["id"]

    prof_a = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len(prof_a["experience"]) == 2
    assert prof_a["experience"][0]["origin_key"]

    # Edit BOTH role and company on experience[0] + edit project[0] name + add genuine manual item.
    exp_list = [dict(prof_a["experience"][0]), dict(prof_a["experience"][1])]
    exp_list[0]["role"] = "Staff Platform Lead"
    exp_list[0]["company"] = "Nimbus Sovereign Holdings"
    exp_list.append(
        {
            "company": "Manual Advisory Co",
            "role": "Technical Advisor",
            "start_date": "2021-01",
            "end_date": "2021-12",
            "location": "Remote",
            "is_internship": False,
            "bullets": ["Advised early architecture"],
        }
    )
    proj_list = [dict(prof_a["projects"][0])]
    proj_list[0]["name"] = "Signal Telemetry Suite (Edited)"

    edit_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={"experience": exp_list, "projects": proj_list},
    )
    assert edit_resp.status_code == 200
    prof_edited = edit_resp.json()
    assert prof_edited["experience"][0]["sync_source"] == "manual_override"
    assert prof_edited["experience"][0]["source_resume_id"] == res_a_id
    assert prof_edited["experience"][0]["source_resume_version"] == 1
    assert prof_edited["experience"][1]["sync_source"] == "resume"
    assert prof_edited["experience"][2]["sync_source"] == "manual"
    assert prof_edited["projects"][0]["sync_source"] == "manual_override"

    # Upload Resume B with changed evidence text, legal suffix, date format, and updated Beta corp.
    doc_b = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer, Acme Labs, Inc.",
        "2024-01 – 2024-12",
        "- Rewrote payment gateway services and automated CI checks.",
        "",
        "Junior Developer | Beta Fixed Systems | Jun 2022 – Dec 2023",
        "- Migrated services cleanly.",
        "",
        "PROJECTS",
        "Signal Tracker",
        "Tech Stack: Python, Redis, Grafana",
        "- Added alerting and SLA dashboards.",
    ]:
        doc_b.add_paragraph(ln)
    buf_b = BytesIO()
    doc_b.save(buf_b)

    for attempt in range(2):
        up_b = await client.post(
            "/api/v1/resumes/upload",
            headers=headers,
            files={
                "file": (
                    f"res_b_{attempt}.docx",
                    buf_b.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert up_b.status_code == 201

    final_prof = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len(final_prof["experience"]) == 3
    overrides = [e for e in final_prof["experience"] if e.get("sync_source") == "manual_override"]
    assert len(overrides) == 1
    assert overrides[0]["role"] == "Staff Platform Lead"
    assert overrides[0]["company"] == "Nimbus Sovereign Holdings"
    assert overrides[0]["source_resume_id"] == res_a_id
    assert overrides[0]["source_resume_version"] == 1

    # Untouched entry updated from Beta Old Corp -> Beta Fixed Systems without duplication.
    resume_exps = [e for e in final_prof["experience"] if e.get("sync_source") == "resume"]
    assert len(resume_exps) == 1
    assert resume_exps[0]["company"] == "Beta Fixed Systems"

    # Manual record survived untouched.
    manuals = [e for e in final_prof["experience"] if e.get("sync_source") == "manual"]
    assert [m["company"] for m in manuals] == ["Manual Advisory Co"]

    # Project override survived without duplicate.
    assert len(final_prof["projects"]) == 1
    assert final_prof["projects"][0]["name"] == "Signal Telemetry Suite (Edited)"
    assert final_prof["projects"][0]["sync_source"] == "manual_override"

    # Unknown-origin certification remained protected.
    assert [c["name"] for c in final_prof["certifications"]] == ["Legacy Unknown Cert"]


@pytest.mark.asyncio
async def test_v23_durable_user_confirmed_and_manual_skill_provenance(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v23-skill-prov@example.com")

    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(select(User).where(User.email == "v23-skill-prov@example.com"))
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()
    profile_row.programming_languages = ["Haskell"]
    profile_row.skills = ["Haskell"]
    await db_session.commit()

    # Upload Resume A extracting Python, Java, and Flask.
    doc_a = docx.Document()
    for ln in [
        "SKILLS",
        "Languages: Python, Java",
        "Frameworks: Flask",
    ]:
        doc_a.add_paragraph(ln)
    buf_a = BytesIO()
    doc_a.save(buf_a)

    up_a = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "skills_a.docx",
                buf_a.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_a.status_code == 201

    prof_a = (await client.get("/api/v1/profile", headers=headers)).json()
    assert "_skill_provenance" not in prof_a["links"]
    assert prof_a["skill_provenance"]["programming_languages"]["python"] == "resume"
    assert prof_a["skill_provenance"]["programming_languages"]["java"] == "resume"

    # Saving unchanged profile must NOT convert extracted skills to manual/user_confirmed.
    unchanged_save = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "headline": "Backend Developer",
            "programming_languages": prof_a["programming_languages"],
            "frameworks": prof_a["frameworks"],
        },
    )
    assert unchanged_save.status_code == 200
    prof_unchanged = unchanged_save.json()
    assert prof_unchanged["skill_provenance"]["programming_languages"]["python"] == "resume"
    assert prof_unchanged["skill_provenance"]["programming_languages"]["java"] == "resume"
    assert "haskell" not in prof_unchanged["skill_provenance"]["programming_languages"]

    # Confirm Python explicitly and manually add Rust; leave Java and Flask resume-derived.
    edit_skills = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "programming_languages": [*prof_unchanged["programming_languages"], "Rust"],
            "confirmed_skills": ["Python"],
        },
    )
    assert edit_skills.status_code == 200
    prof_confirmed = edit_skills.json()
    assert prof_confirmed["skill_provenance"]["programming_languages"]["python"] == "user_confirmed"
    assert prof_confirmed["skill_provenance"]["programming_languages"]["rust"] == "manual"
    assert prof_confirmed["skill_provenance"]["programming_languages"]["java"] == "resume"

    # Upload Resume B omitting Python, Java, and Flask, and introducing Go + FastAPI.
    doc_b = docx.Document()
    for ln in [
        "SKILLS",
        "Languages: Go",
        "Frameworks: FastAPI",
    ]:
        doc_b.add_paragraph(ln)
    buf_b = BytesIO()
    doc_b.save(buf_b)

    up_b = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "skills_b.docx",
                buf_b.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_b.status_code == 201

    prof_b = (await client.get("/api/v1/profile", headers=headers)).json()
    assert set(prof_b["programming_languages"]) == {"Haskell", "Python", "Rust", "Go"}
    assert "Java" not in prof_b["programming_languages"]
    assert prof_b["frameworks"] == ["FastAPI"]
    assert "Flask" not in prof_b["frameworks"]
    assert prof_b["skill_provenance"]["programming_languages"]["python"] == "user_confirmed"
    assert prof_b["skill_provenance"]["programming_languages"]["rust"] == "manual"

    # Re-upload Resume C with Python + Go: zero duplicates across all skill arrays.
    doc_c = docx.Document()
    for ln in [
        "SKILLS",
        "Languages: Python, Go",
        "Frameworks: FastAPI",
    ]:
        doc_c.add_paragraph(ln)
    buf_c = BytesIO()
    doc_c.save(buf_c)

    for idx in range(2):
        up_c = await client.post(
            "/api/v1/resumes/upload",
            headers=headers,
            files={
                "file": (
                    f"skills_c_{idx}.docx",
                    buf_c.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert up_c.status_code == 201

    prof_c = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len([s for s in prof_c["programming_languages"] if s.lower() == "python"]) == 1
    assert len([s for s in prof_c["skills"] if s.lower() == "python"]) == 1
    assert prof_c["skill_provenance"]["programming_languages"]["python"] == "user_confirmed"
    assert "_skill_provenance" not in prof_c["links"]


@pytest.mark.asyncio
async def test_v24_unknown_provenance_and_legacy_policy_protection(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v24-unknown-legacy@example.com")

    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(select(User).where(User.email == "v24-unknown-legacy@example.com"))
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()

    # Seed Case A (legacy experience, no provenance), Case B (legacy education, no provenance),
    # Case C (partial legacy metadata alongside unknown user-maintained record), Case D
    # (explicit sync_source="resume"), and Case E (explicit sync_source="manual_override").
    profile_row.experience = [
        {
            "company": "Acme Labs",
            "role": "Backend Engineer",
            "start_date": "2024-01",
            "end_date": "2024-12",
            "description": "User-maintained payment core description",
            "bullets": ["Built payment services", "Reduced checkout latency by 30%"],
        },
        {
            "company": "Old Extracted Corp",
            "role": "Junior Developer",
            "start_date": "2022-01",
            "end_date": "2022-12",
            "evidence_text": "Junior Developer | Old Extracted Corp | Jan 2022 – Dec 2022",
            "source_section": "EXPERIENCE",
        },
        {
            "company": "Explicit Old Co",
            "role": "Platform Intern",
            "start_date": "2021-06",
            "end_date": "2021-08",
            "bullets": ["Old extracted bullet"],
            "source_resume_id": "res-old-1",
            "source_resume_version": 1,
            "evidence_text": "Platform Intern | Explicit Old Co",
            "source_section": "EXPERIENCE",
            "sync_source": "resume",
        },
        {
            "company": "Custom Override Co",
            "role": "Staff Architect",
            "start_date": "2023-01",
            "end_date": "2023-12",
            "bullets": ["User override bullet"],
            "origin_key": "exp|override orig co|solutions architect|2023-01",
            "source_resume_id": "res-old-1",
            "source_resume_version": 1,
            "evidence_text": "Solutions Architect | Override Orig Co | Jan 2023 – Dec 2023",
            "source_section": "EXPERIENCE",
            "sync_source": "manual_override",
        },
    ]
    profile_row.education = [
        {
            "institution": "North Valley College",
            "degree": "Bachelor of Technology",
            "field_of_study": "Computer Science",
            "graduation_year": 2025,
            "cgpa": "9.1/10",
            "university": "Legacy University Name",
        }
    ]
    profile_row.projects = [
        {
            "name": "Legacy Ledger",
            "description": "User-maintained project description",
            "bullets": ["Implemented double-entry ledger"],
            "technologies": ["Python", "SQLite"],
            "link": "https://example.com/legacy-ledger",
        }
    ]
    await db_session.commit()

    # Upload a new resume matching Case A, Case B, Case E, plus project Legacy Ledger,
    # replacing Case C partial-metadata & Case D explicit resume items cleanly.
    doc = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer | Acme Labs | Jan 2024 – Dec 2024",
        "- Incoming resume bullet that must NOT replace unknown bullets",
        "",
        "Solutions Architect | Override Orig Co | Jan 2023 – Dec 2023",
        "- Incoming override bullet",
        "",
        "Systems Engineer | New Verified Systems | Feb 2025 – Present",
        "- Built distributed workers.",
        "",
        "EDUCATION",
        "Bachelor of Technology, Computer Science",
        "North Valley College",
        "2025",
        "",
        "PROJECTS",
        "Legacy Ledger",
        "Tech Stack: Python",
        "- Incoming overwritten project bullet",
    ]:
        doc.add_paragraph(ln)
    buf = BytesIO()
    doc.save(buf)

    for idx in range(2):
        up = await client.post(
            "/api/v1/resumes/upload",
            headers=headers,
            files={
                "file": (
                    f"reconcile_{idx}.docx",
                    buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert up.status_code == 201

    prof = (await client.get("/api/v1/profile", headers=headers)).json()

    # Case A: unknown-provenance experience kept bullets, description, and unknown origin.
    acme = [e for e in prof["experience"] if e["company"] == "Acme Labs"]
    assert len(acme) == 1
    assert acme[0]["bullets"] == ["Built payment services", "Reduced checkout latency by 30%"]
    assert acme[0]["description"] == "User-maintained payment core description"
    assert acme[0]["sync_source"] is None
    assert acme[0]["source_resume_id"] is None

    # Case C & Case D: partial legacy metadata & explicit sync_source="resume" were superseded.
    companies = [e["company"] for e in prof["experience"]]
    assert "Old Extracted Corp" not in companies
    assert "Explicit Old Co" not in companies
    assert "New Verified Systems" in companies

    # Case E: manual_override survived intact.
    overridden = [e for e in prof["experience"] if e.get("sync_source") == "manual_override"]
    assert len(overridden) == 1
    assert overridden[0]["company"] == "Custom Override Co"
    assert overridden[0]["bullets"] == ["User override bullet"]

    # Case B: unknown-provenance education was NOT overwritten by incoming matching education.
    assert len(prof["education"]) == 1
    assert prof["education"][0]["cgpa"] == "9.1/10"
    assert prof["education"][0]["university"] == "Legacy University Name"
    assert prof["education"][0]["sync_source"] is None

    # Unknown-provenance project preserved bullets, description, technologies, and link.
    assert len(prof["projects"]) == 1
    assert prof["projects"][0]["bullets"] == ["Implemented double-entry ledger"]
    assert prof["projects"][0]["description"] == "User-maintained project description"
    assert prof["projects"][0]["link"] == "https://example.com/legacy-ledger"


@pytest.mark.asyncio
async def test_v24_legacy_extracted_records_backfill_stable_origin_key_before_edits(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v24-legacy-origin@example.com")

    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(select(User).where(User.email == "v24-legacy-origin@example.com"))
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()

    # Seed Case A (v2.1 experience without origin_key) and Case B (v2.1 project without origin_key).
    profile_row.experience = [
        {
            "company": "V21 Labs",
            "role": "Backend Engineer",
            "start_date": "Jan 2024",
            "end_date": "Dec 2024",
            "bullets": ["Built initial APIs"],
            "source_resume_id": "v21-resume-id",
            "source_resume_version": 1,
            "evidence_text": "Backend Engineer | V21 Labs | Jan 2024 – Dec 2024",
            "source_section": "EXPERIENCE",
            "sync_source": "resume",
        }
    ]
    profile_row.projects = [
        {
            "name": "PulseGrid",
            "dates": "Mar 2024 – May 2024",
            "technologies": ["Python", "FastAPI"],
            "bullets": ["Built telemetry ingestor"],
            "source_resume_id": "v21-resume-id",
            "source_resume_version": 1,
            "evidence_text": "PulseGrid | Python, FastAPI",
            "source_section": "PROJECTS",
            "sync_source": "resume",
        }
    ]
    await db_session.commit()

    prof_initial = (await client.get("/api/v1/profile", headers=headers)).json()
    assert prof_initial["experience"][0]["origin_key"] is None
    assert prof_initial["projects"][0]["origin_key"] is None

    # Edit BOTH role & company on v2.1 experience, edit project name, and add manual record.
    exp_edit = dict(prof_initial["experience"][0])
    exp_edit["role"] = "Senior Systems Architect (Renamed)"
    exp_edit["company"] = "Nimbus Sovereign Corp (Renamed)"
    manual_exp = {
        "company": "Genuinely Manual Ltd",
        "role": "Independent Advisor",
        "start_date": "2020-01",
        "end_date": "2021-01",
        "is_internship": False,
        "bullets": ["Advisory role"],
    }
    proj_edit = dict(prof_initial["projects"][0])
    proj_edit["name"] = "PulseGrid Sovereign Edition"

    first_save = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={"experience": [exp_edit, manual_exp], "projects": [proj_edit]},
    )
    assert first_save.status_code == 200
    saved1 = first_save.json()
    exp_origin_1 = saved1["experience"][0]["origin_key"]
    proj_origin_1 = saved1["projects"][0]["origin_key"]
    assert exp_origin_1 == "exp|v21 labs|backend engineer|2024-01"
    assert proj_origin_1 is not None and proj_origin_1.startswith("proj|pulsegrid|")
    assert saved1["experience"][0]["source_resume_id"] == "v21-resume-id"
    assert saved1["experience"][1]["sync_source"] == "manual"
    assert saved1["experience"][1]["origin_key"] is None

    # Case C: Repeat edit must keep exact original origin_key unchanged.
    exp_repeat = dict(saved1["experience"][0])
    exp_repeat["role"] = "Principal Platform Architect (Second Edit)"
    second_save = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={"experience": [exp_repeat, saved1["experience"][1]]},
    )
    assert second_save.status_code == 200
    saved2 = second_save.json()
    assert saved2["experience"][0]["origin_key"] == exp_origin_1

    # Upload revised Resume B where BOTH evidence_text and formatting changed completely.
    doc_b = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer, V21 Labs, Inc.",
        "2024-01 – 2024-12",
        "- Rewrote distributed event workers with revised bullet text.",
        "",
        "PROJECTS",
        "PulseGrid",
        "Mar 2024 – May 2024",
        "Tech Stack: Python, FastAPI, Prometheus",
        "- Added OpenTelemetry exporters and revised summary.",
    ]:
        doc_b.add_paragraph(ln)
    buf_b = BytesIO()
    doc_b.save(buf_b)

    up_b = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "v21_corrected.docx",
                buf_b.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up_b.status_code == 201

    final_prof = (await client.get("/api/v1/profile", headers=headers)).json()
    # Exactly 1 overridden experience + 1 manual experience; no duplicate created.
    assert len(final_prof["experience"]) == 2
    assert final_prof["experience"][0]["role"] == "Principal Platform Architect (Second Edit)"
    assert final_prof["experience"][0]["company"] == "Nimbus Sovereign Corp (Renamed)"
    assert final_prof["experience"][0]["origin_key"] == exp_origin_1
    assert final_prof["experience"][1]["sync_source"] == "manual"
    assert final_prof["experience"][1]["origin_key"] is None

    # Exactly 1 overridden project; no duplicate created.
    assert len(final_prof["projects"]) == 1
    assert final_prof["projects"][0]["name"] == "PulseGrid Sovereign Edition"
    assert final_prof["projects"][0]["origin_key"] == proj_origin_1


@pytest.mark.asyncio
async def test_v24_category_specific_entity_matching_prevents_accidental_merges(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User

    get_settings.cache_clear()
    headers = await _register_and_auth_headers(client, "v24-entity-guards@example.com")

    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(
            select(User).where(User.email == "v24-entity-guards@example.com")
        )
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()

    # Case A: Similar project name with different dates/tech must NOT merge.
    # Case D baseline: Seed a manual_override project that matches on strong identity.
    # Case B: Same certification name from different issuer (AWS vs Google Cloud).
    # Case C: Backend Engineer at Acme Labs (manual_override) overlapping with Frontend Engineer.
    profile_row.projects = [
        {
            "name": "Campus Safety Dashboard",
            "dates": "Jan 2024 – Mar 2024",
            "technologies": ["React", "Node.js"],
            "bullets": ["First safety dashboard"],
            "origin_key": "proj|campus safety dashboard|2024-01..2024-03|node js,react|",
            "sync_source": "manual_override",
        },
        {
            "name": "Pulse Metrics Suite (Edited)",
            "dates": "Feb 2024 – Apr 2024",
            "technologies": ["Python", "FastAPI"],
            "link": "https://github.com/org/pulse-metrics",
            "bullets": ["Edited pulse metrics bullet"],
            "origin_key": (
                "proj|pulse metrics tracker|2024-02..2024-04|"
                "fastapi,python|github.com/org/pulse-metrics"
            ),
            "sync_source": "manual_override",
        },
        {
            "name": "Latency Monitor",
            "dates": "May 2024 – Jul 2024",
            "technologies": ["Go"],
            "bullets": ["Old initial bullet"],
            "source_resume_id": "prior-res-1",
            "source_resume_version": 1,
            "evidence_text": "Latency Monitor | Go",
            "sync_source": "resume",
        },
    ]
    profile_row.certifications = [
        {
            "name": "Cloud Architecture Certificate",
            "issuer": "AWS",
            "year": "2024",
            "sync_source": "manual",
        }
    ]
    profile_row.experience = [
        {
            "company": "Acme Labs",
            "role": "Backend Engineer",
            "start_date": "Jan 2024",
            "end_date": "Dec 2024",
            "bullets": ["Built API services"],
            "origin_key": "exp|acme labs|backend engineer|2024-01",
            "sync_source": "manual_override",
        }
    ]
    await db_session.commit()

    doc = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Frontend Engineer | Acme Labs | Jan 2024 – Dec 2024",
        "- Built UI components.",
        "",
        "PROJECTS",
        "Campus Safety Dashboards",
        "Aug 2024 – Nov 2024",
        "Tech Stack: Python, FastAPI",
        "- Built second safety portal.",
        "",
        "Pulse Metrics Tracker",
        "Feb 2024 – Apr 2024",
        "Tech Stack: Python, FastAPI",
        "https://github.com/org/pulse-metrics",
        "- Updated upstream bullet.",
        "",
        "Latency Monitor",
        "May 2024 – Jul 2024",
        "Tech Stack: Go, Prometheus",
        "- Corrected distributed latency tracing.",
        "",
        "CERTIFICATIONS",
        "Cloud Architecture Certificate | Google Cloud | 2024",
    ]:
        doc.add_paragraph(ln)
    buf = BytesIO()
    doc.save(buf)

    # Case E: repeated uploads must remain deterministic with zero extra duplicates.
    for idx in range(2):
        up = await client.post(
            "/api/v1/resumes/upload",
            headers=headers,
            files={
                "file": (
                    f"guards_{idx}.docx",
                    buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert up.status_code == 201

    prof = (await client.get("/api/v1/profile", headers=headers)).json()

    # Case A + Case D: Campus Safety Dashboard & Dashboards stay separate;
    # Pulse Metrics override kept; Latency Monitor updated in place.
    proj_names = [p["name"] for p in prof["projects"]]
    assert "Campus Safety Dashboard" in proj_names
    assert "Campus Safety Dashboards" in proj_names
    assert "Pulse Metrics Suite (Edited)" in proj_names
    assert "Pulse Metrics Tracker" not in proj_names
    latency_projs = [p for p in prof["projects"] if p["name"] == "Latency Monitor"]
    assert len(latency_projs) == 1
    assert latency_projs[0]["bullets"] == ["Corrected distributed latency tracing."]
    assert len(prof["projects"]) == 4

    # Case B: Same certification name from AWS vs Google Cloud remained separate.
    cert_issuers = {(c["name"], c["issuer"]) for c in prof["certifications"]}
    assert ("Cloud Architecture Certificate", "AWS") in cert_issuers
    assert ("Cloud Architecture Certificate", "Google Cloud") in cert_issuers
    assert len(prof["certifications"]) == 2

    # Case C: Backend Engineer & Frontend Engineer at Acme Labs (same dates) remained separate.
    role_pairs = {(e["company"], e["role"]) for e in prof["experience"]}
    assert ("Acme Labs", "Backend Engineer") in role_pairs
    assert ("Acme Labs", "Frontend Engineer") in role_pairs
    assert len(prof["experience"]) == 2


@pytest.mark.asyncio
async def test_v25_education_field_of_study_conflict_and_reconciliation(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User
    from app.services.profile_provenance import (
        compute_origin_key,
        matches_override_item,
        records_match_for_reconciliation,
    )
    from app.services.resume_service import ResumeService

    get_settings.cache_clear()

    # Case A: Same institution, degree, graduation_year, conflicting field_of_study must NOT match.
    cs_override = {
        "institution": "North Valley College",
        "degree": "Bachelor of Technology",
        "field_of_study": "Computer Science",
        "graduation_year": 2025,
        "origin_key": compute_origin_key(
            "edu",
            {
                "institution": "North Valley College",
                "degree": "B.Tech",
                "field_of_study": "Computer Science",
                "graduation_year": 2025,
            },
        ),
        "sync_source": "manual_override",
        "source_resume_id": "res-edu-1",
    }
    ee_incoming = {
        "institution": "North Valley College",
        "degree": "Bachelor of Technology",
        "field_of_study": "Electrical Engineering",
        "graduation_year": 2025,
        "origin_key": compute_origin_key(
            "edu",
            {
                "institution": "North Valley College",
                "degree": "Bachelor of Technology",
                "field_of_study": "Electrical Engineering",
                "graduation_year": 2025,
            },
        ),
        "sync_source": "resume",
        "source_resume_id": "res-edu-2",
    }
    assert not matches_override_item("edu", cs_override, ee_incoming)
    assert not records_match_for_reconciliation("edu", cs_override, ee_incoming)
    reconciled_case_a = ResumeService._reconcile_section_items(
        [cs_override], [ee_incoming], section_kind="edu"
    )
    assert len(reconciled_case_a) == 2
    assert {item["field_of_study"] for item in reconciled_case_a} == {
        "Computer Science",
        "Electrical Engineering",
    }

    # Case B: Same field of study with equivalent formatting ("&" vs "and", "B.Tech" vs full).
    btech_amp = {
        "institution": "North Valley College",
        "degree": "B.Tech",
        "field_of_study": "Computer Science & Engineering",
        "graduation_year": 2025,
        "sync_source": "resume",
        "source_resume_id": "res-edu-1",
    }
    btech_and = {
        "institution": "North Valley College",
        "degree": "Bachelor of Technology",
        "field_of_study": "Computer Science and Engineering",
        "graduation_year": 2025,
        "origin_key": compute_origin_key(
            "edu",
            {
                "institution": "North Valley College",
                "degree": "Bachelor of Technology",
                "field_of_study": "Computer Science and Engineering",
                "graduation_year": 2025,
            },
        ),
        "sync_source": "resume",
        "source_resume_id": "res-edu-2",
    }
    assert records_match_for_reconciliation("edu", btech_amp, btech_and)
    reconciled_case_b = ResumeService._reconcile_section_items(
        [btech_amp], [btech_and], section_kind="edu"
    )
    assert len(reconciled_case_b) == 1
    assert reconciled_case_b[0]["degree"] == "Bachelor of Technology"

    # Case C & Case D end-to-end: Legacy qualification without origin_key + manual override.
    headers = await _register_and_auth_headers(client, "v25-edu-match@example.com")
    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(select(User).where(User.email == "v25-edu-match@example.com"))
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()

    # Seed Case C (legacy record without origin_key) and another record to edit as Case D.
    profile_row.education = [
        {
            "institution": "North Valley College",
            "degree": "B.Tech",
            "field_of_study": "Computer Science & Engineering",
            "graduation_year": 2025,
            "cgpa": "9.1/10",
            "source_resume_id": "legacy-edu-res",
            "source_resume_version": 1,
            "evidence_text": "B.Tech Computer Science & Engineering, North Valley College",
            "source_section": "EDUCATION",
            "sync_source": "resume",
        }
    ]
    await db_session.commit()

    # User edits education record (visible field_of_study and cgpa) via profile API -> Case D.
    prof_0 = (await client.get("/api/v1/profile", headers=headers)).json()
    assert prof_0["education"][0]["origin_key"] is None
    edu_edit = dict(prof_0["education"][0])
    edu_edit["field_of_study"] = "Computer Science & Engineering (Honors)"
    edu_edit["cgpa"] = "9.4/10"
    put_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={"education": [edu_edit]},
    )
    assert put_resp.status_code == 200
    saved_edu = put_resp.json()["education"][0]
    assert saved_edu["sync_source"] == "manual_override"
    assert saved_edu["origin_key"] is not None

    # Corrected resume has the original CS & Engineering degree AND a second EE degree.
    doc = docx.Document()
    for ln in [
        "EDUCATION",
        "Bachelor of Technology, Computer Science and Engineering",
        "North Valley College",
        "Expected 2025",
        "",
        "Bachelor of Technology, Electrical Engineering",
        "North Valley College",
        "Expected 2025",
    ]:
        doc.add_paragraph(ln)
    buf = BytesIO()
    doc.save(buf)

    up = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "edu_v25.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up.status_code == 201

    final_prof = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len(final_prof["education"]) == 2
    fields = [e["field_of_study"] for e in final_prof["education"]]
    assert "Computer Science & Engineering (Honors)" in fields
    assert "Electrical Engineering" in fields
    assert "Computer Science and Engineering" not in fields
    honors = [
        e
        for e in final_prof["education"]
        if e["field_of_study"] == "Computer Science & Engineering (Honors)"
    ][0]
    assert honors["cgpa"] == "9.4/10"
    assert honors["sync_source"] == "manual_override"


@pytest.mark.asyncio
async def test_v25_employer_similarity_and_legal_suffix_reconciliation(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "heuristic")
    from app.core.config import get_settings
    from app.models.candidate_profile import CandidateProfile
    from app.models.user import User
    from app.services.profile_provenance import (
        canon_company_text,
        compute_origin_key,
        matches_override_item,
        records_match_for_reconciliation,
    )
    from app.services.resume_service import ResumeService

    get_settings.cache_clear()

    # Case A: Similar company names ("Acme Labs" vs "Acme Labs Group") must NOT merge.
    acme_labs = {
        "company": "Acme Labs",
        "role": "Backend Engineer",
        "start_date": "Jan 2024",
        "evidence_text": "Backend Engineer | Acme Labs | Jan 2024 – Present",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Labs", "role": "Backend Engineer", "start_date": "Jan 2024"},
        ),
        "sync_source": "manual_override",
        "source_resume_id": "exp-res-1",
    }
    acme_labs_group = {
        "company": "Acme Labs Group",
        "role": "Backend Engineer",
        "start_date": "Jan 2024",
        "evidence_text": "Backend Engineer | Acme Labs Group | Jan 2024 – Present",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Labs Group", "role": "Backend Engineer", "start_date": "Jan 2024"},
        ),
        "sync_source": "resume",
        "source_resume_id": "exp-res-2",
    }
    assert canon_company_text("Acme Labs Group") == "acme labs group"
    assert not matches_override_item("exp", acme_labs, acme_labs_group)
    assert not records_match_for_reconciliation("exp", acme_labs, acme_labs_group)
    assert (
        len(
            ResumeService._reconcile_section_items(
                [acme_labs], [acme_labs_group], section_kind="exp"
            )
        )
        == 2
    )

    # Case B: Genuine legal suffix normalization ("Acme Labs LLC" vs "Acme Labs") still matches.
    acme_llc = {
        "company": "Acme Labs LLC",
        "role": "Backend Engineer",
        "start_date": "Jan 2024",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Labs LLC", "role": "Backend Engineer", "start_date": "Jan 2024"},
        ),
        "sync_source": "resume",
        "source_resume_id": "exp-res-1",
    }
    acme_plain = {
        "company": "Acme Labs",
        "role": "Backend Engineer",
        "start_date": "Jan 2024",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Labs", "role": "Backend Engineer", "start_date": "Jan 2024"},
        ),
        "sync_source": "resume",
        "source_resume_id": "exp-res-2",
    }
    assert canon_company_text("Acme Labs LLC") == "acme labs"
    assert records_match_for_reconciliation("exp", acme_llc, acme_plain)
    reconciled_llc = ResumeService._reconcile_section_items(
        [acme_llc], [acme_plain], section_kind="exp"
    )
    assert len(reconciled_llc) == 1
    assert reconciled_llc[0]["company"] == "Acme Labs"

    # Case C: Different employers ("Acme Systems" vs "Acme Solutions") must stay separate.
    acme_systems = {
        "company": "Acme Systems",
        "role": "Platform Engineer",
        "start_date": "May 2023",
        "evidence_text": "Platform Engineer | Acme Systems | May 2023",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Systems", "role": "Platform Engineer", "start_date": "May 2023"},
        ),
        "sync_source": "manual_override",
        "source_resume_id": "exp-res-1",
    }
    acme_solutions = {
        "company": "Acme Solutions",
        "role": "Platform Engineer",
        "start_date": "May 2023",
        "evidence_text": "Platform Engineer | Acme Solutions | May 2023",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Solutions", "role": "Platform Engineer", "start_date": "May 2023"},
        ),
        "sync_source": "resume",
        "source_resume_id": "exp-res-2",
    }
    assert not matches_override_item("exp", acme_systems, acme_solutions)
    assert not records_match_for_reconciliation("exp", acme_systems, acme_solutions)
    assert (
        len(
            ResumeService._reconcile_section_items(
                [acme_systems], [acme_solutions], section_kind="exp"
            )
        )
        == 2
    )

    # Case D & Case E end-to-end: User changes visible company on override retaining origin_key
    # ("Acme Labs LLC") and distinct role ("Frontend Engineer" at Acme Labs) stays separate.
    headers = await _register_and_auth_headers(client, "v25-emp-match@example.com")
    await client.get("/api/v1/profile", headers=headers)
    user_row = (
        await db_session.execute(select(User).where(User.email == "v25-emp-match@example.com"))
    ).scalar_one()
    profile_row = (
        await db_session.execute(
            select(CandidateProfile).where(CandidateProfile.user_id == user_row.id)
        )
    ).scalar_one()

    profile_row.experience = [
        {
            "company": "Renamed Visibility Corp",
            "role": "Backend Engineer",
            "start_date": "Jan 2024",
            "end_date": "Dec 2024",
            "bullets": ["User-edited company display"],
            "origin_key": "exp|acme labs|backend engineer|2024-01",
            "source_resume_id": "exp-orig-1",
            "source_resume_version": 1,
            "evidence_text": "Backend Engineer | Acme Labs LLC | Jan 2024 – Dec 2024",
            "sync_source": "manual_override",
        }
    ]
    await db_session.commit()

    doc = docx.Document()
    for ln in [
        "EXPERIENCE",
        "Backend Engineer | Acme Labs Limited | 2024-01 – 2024-12",
        "- Upstream backend bullet",
        "",
        "Frontend Engineer | Acme Labs | Jan 2024 – Dec 2024",
        "- Built design system",
    ]:
        doc.add_paragraph(ln)
    buf = BytesIO()
    doc.save(buf)

    up = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={
            "file": (
                "exp_v25.docx",
                buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert up.status_code == 201

    final_prof = (await client.get("/api/v1/profile", headers=headers)).json()
    assert len(final_prof["experience"]) == 2
    by_role = {e["role"]: e for e in final_prof["experience"]}
    assert by_role["Backend Engineer"]["company"] == "Renamed Visibility Corp"
    assert by_role["Backend Engineer"]["sync_source"] == "manual_override"
    assert by_role["Frontend Engineer"]["company"] == "Acme Labs"
    assert by_role["Frontend Engineer"]["sync_source"] == "resume"


def test_v26_trailing_legal_suffix_normalization_preserves_internal_words() -> None:
    from app.services.profile_provenance import (
        canon_company_text,
        compute_origin_key,
        matches_override_item,
        records_match_for_reconciliation,
    )
    from app.services.resume_service import ResumeService

    # Internal meaningful words must NOT be stripped.
    assert canon_company_text("Limited Systems") == "limited systems"
    assert canon_company_text("Systems") == "systems"
    assert canon_company_text("Acme Incorporated Technologies") == "acme incorporated technologies"
    assert canon_company_text("Acme Technologies") == "acme technologies"

    # Genuine trailing legal suffixes (Pvt. Ltd., Inc., LLC, stacked) normalize cleanly.
    assert canon_company_text("Acme Labs LLC") == "acme labs"
    assert canon_company_text("Acme Labs Pvt. Ltd.") == "acme labs"
    assert canon_company_text("Acme Labs, Inc.") == "acme labs"
    assert canon_company_text("Acme Labs, Corp., Ltd.") == "acme labs"
    assert canon_company_text("Acme Labs") == "acme labs"

    # Case 1: "Limited Systems" and "Systems" remain separate in reconciliation and overrides.
    limited_sys = {
        "company": "Limited Systems",
        "role": "Platform Engineer",
        "start_date": "Jan 2024",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Limited Systems", "role": "Platform Engineer", "start_date": "Jan 2024"},
        ),
        "sync_source": "manual_override",
        "source_resume_id": "v26-r1",
    }
    plain_sys = {
        "company": "Systems",
        "role": "Platform Engineer",
        "start_date": "Jan 2024",
        "origin_key": compute_origin_key(
            "exp", {"company": "Systems", "role": "Platform Engineer", "start_date": "Jan 2024"}
        ),
        "sync_source": "resume",
        "source_resume_id": "v26-r2",
    }
    assert not matches_override_item("exp", limited_sys, plain_sys)
    assert not records_match_for_reconciliation("exp", limited_sys, plain_sys)
    assert (
        len(ResumeService._reconcile_section_items([limited_sys], [plain_sys], section_kind="exp"))
        == 2
    )

    # Case 2: "Acme Incorporated Technologies" and "Acme Technologies" remain separate.
    acme_inc_tech = {
        "company": "Acme Incorporated Technologies",
        "role": "Backend Engineer",
        "start_date": "May 2024",
        "origin_key": compute_origin_key(
            "exp",
            {
                "company": "Acme Incorporated Technologies",
                "role": "Backend Engineer",
                "start_date": "May 2024",
            },
        ),
        "sync_source": "manual_override",
        "source_resume_id": "v26-r1",
    }
    acme_tech = {
        "company": "Acme Technologies",
        "role": "Backend Engineer",
        "start_date": "May 2024",
        "origin_key": compute_origin_key(
            "exp",
            {"company": "Acme Technologies", "role": "Backend Engineer", "start_date": "May 2024"},
        ),
        "sync_source": "resume",
        "source_resume_id": "v26-r2",
    }
    assert not matches_override_item("exp", acme_inc_tech, acme_tech)
    assert not records_match_for_reconciliation("exp", acme_inc_tech, acme_tech)
    assert (
        len(
            ResumeService._reconcile_section_items(
                [acme_inc_tech], [acme_tech], section_kind="exp"
            )
        )
        == 2
    )

    # Cases 3, 4, 5: Trailing LLC, Pvt. Ltd., and Inc. reconcile cleanly to Acme Labs.
    for variant in ("Acme Labs LLC", "Acme Labs Pvt. Ltd.", "Acme Labs, Inc."):
        prev_rec = {
            "company": variant,
            "role": "Backend Engineer",
            "start_date": "Jan 2024",
            "origin_key": compute_origin_key(
                "exp", {"company": variant, "role": "Backend Engineer", "start_date": "Jan 2024"}
            ),
            "sync_source": "resume",
            "source_resume_id": "v26-r1",
        }
        next_rec = {
            "company": "Acme Labs",
            "role": "Backend Engineer",
            "start_date": "Jan 2024",
            "origin_key": compute_origin_key(
                "exp",
                {"company": "Acme Labs", "role": "Backend Engineer", "start_date": "Jan 2024"},
            ),
            "sync_source": "resume",
            "source_resume_id": "v26-r2",
        }
        assert records_match_for_reconciliation("exp", prev_rec, next_rec)
        reconciled = ResumeService._reconcile_section_items(
            [prev_rec], [next_rec], section_kind="exp"
        )
        assert len(reconciled) == 1
        assert reconciled[0]["company"] == "Acme Labs"


@pytest.mark.asyncio
async def test_v31_adjacent_internships_without_bullets_or_blank_lines() -> None:
    raw = "\n".join(
        [
            "Riya Sharma",
            "riya.sharma@example.com | Bengaluru, India",
            "INTERNSHIPS",
            "Cyber Security Intern (Offline)",
            "XpertIntern & Cyberous Pvt. Ltd.",
            "October 2026 to November 2026",
            "Completed four-week offline Cyber Security assignments and project work.",
            "Data Analyst Intern",
            "Bluestock Fintech",
            "May 2026 to July 2026",
            (
                "Python/Pandas data cleaning on mutual fund NAV datasets "
                "and Streamlit/Plotly dashboards."
            ),
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)

    assert len(parsed.internship_experience) == 2
    assert len(parsed.experience) == 0

    first, second = parsed.internship_experience
    assert first.role == "Cyber Security Intern (Offline)"
    assert first.company == "XpertIntern & Cyberous Pvt. Ltd."
    assert first.start_date == "October 2026"
    assert first.end_date == "November 2026"
    assert first.is_internship is True
    assert "four-week offline Cyber Security" in (first.description or "")

    assert second.role == "Data Analyst Intern"
    assert second.company == "Bluestock Fintech"
    assert second.start_date == "May 2026"
    assert second.end_date == "July 2026"
    assert second.is_internship is True
    assert "mutual fund NAV datasets" in (second.description or "")


@pytest.mark.asyncio
async def test_v31_detached_project_descriptions_and_titles_consistent_with_chunks() -> None:
    raw = "\n".join(
        [
            "PROJECTS",
            "DevFlow – AI-Assisted Code Review & Collaboration Platform",
            "Tech Stack: FastAPI, React, PostgreSQL",
            "",
            (
                "Built a multi-user code review workflow with diff annotations "
                "and asynchronous status updates."
            ),
            "",
            "PharmaGuard / AIVOA – AI Customer Complaint Management",
            "",
            (
                "Engineered an 8-node LangGraph workflow with Groq structured outputs, "
                "human-in-the-loop review, PostgreSQL audit trail, and 23 pytest API tests."
            ),
            "",
            "DPI Governance AI – NLP & Decision Support Platform",
            "Implemented document classification and retrieval scoring for civic policy filings.",
            "",
            "CareerPilot AI – Full-Stack RAG & Document Intelligence",
            "Designed versioned resume ingestion and hybrid section chunking backed by pgvector.",
            "",
            "IIMBx Course Helpdesk – AI Safety & Reliability Suite",
            "",
            (
                "Hardened an AI helpdesk backend with 148 pytest checks covering validation, "
                "caching, idempotency, prompt-injection defense, and error handling."
            ),
            "",
            "Invoice Checker – Structured LLM Extraction & Validation API",
            (
                "Automated invoice JSON extraction via Gemini API with MIME-type/binary "
                "signature checks, Pydantic schemas, and 26 offline pytest tests."
            ),
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)

    assert len(parsed.projects) == 6
    assert [p.name for p in parsed.projects] == [
        "DevFlow – AI-Assisted Code Review & Collaboration Platform",
        "PharmaGuard / AIVOA – AI Customer Complaint Management",
        "DPI Governance AI – NLP & Decision Support Platform",
        "CareerPilot AI – Full-Stack RAG & Document Intelligence",
        "IIMBx Course Helpdesk – AI Safety & Reliability Suite",
        "Invoice Checker – Structured LLM Extraction & Validation API",
    ]
    assert "8-node LangGraph workflow" in (parsed.projects[1].description or "")
    assert "148 pytest checks" in (parsed.projects[4].description or "")
    assert "Automated invoice JSON extraction" in (parsed.projects[5].description or "")
    assert all(p.link is None for p in parsed.projects)
    assert all(p.dates is None for p in parsed.projects)

    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1)
    project_chunks = [c for c in chunks if c.section_name == "projects"]
    assert len(project_chunks) == 6
    assert [c.chunk_metadata["project_title"] for c in project_chunks] == [
        p.name for p in parsed.projects
    ]

    # Hyphenated compound starting with "Built-In" must still remain a distinct project title.
    compound_raw = "\n".join(
        [
            "PROJECTS",
            "Built-In Tools Dashboard",
            "Tech Stack: TypeScript, React",
            "Developed an internal operations workspace with live telemetry widgets.",
        ]
    )
    compound_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(compound_raw), compound_raw
    )
    assert len(compound_parsed.projects) == 1
    assert compound_parsed.projects[0].name == "Built-In Tools Dashboard"
    assert "internal operations workspace" in (compound_parsed.projects[0].description or "")


@pytest.mark.asyncio
async def test_v31_achievements_and_leadership_combined_heading_classifies_certifications() -> None:
    raw = "\n".join(
        [
            "SKILLS",
            "Python, Power BI, SQL",
            "ACHIEVEMENTS & LEADERSHIP",
            "• Microsoft Power BI Data Analyst (PL-300)",
            "• Oracle AI Foundations – Agentic AI",
            "• NPTEL Cloud & Distributed Systems – Elite (73%)",
            "• Rank 1 Winner, Nexus AI Quiz Ignite 2026",
            "• Google Student Ambassador 2026",
            "• T&P Coordinator & Tech Fest Coordinator",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)

    assert len(parsed.certifications) == 3
    cert_names = [c.name for c in parsed.certifications]
    assert cert_names == [
        "Microsoft Power BI Data Analyst (PL-300)",
        "Oracle AI Foundations – Agentic AI",
        "NPTEL Cloud & Distributed Systems – Elite (73%)",
    ]
    assert all(c.source_section == "ACHIEVEMENTS & LEADERSHIP" for c in parsed.certifications)
    assert all(c.issuer is None for c in parsed.certifications)

    assert [a.title for a in parsed.achievements] == ["Rank 1 Winner, Nexus AI Quiz Ignite 2026"]
    assert [item.role for item in parsed.leadership] == [
        "Google Student Ambassador 2026",
        "T&P Coordinator & Tech Fest Coordinator",
    ]


@pytest.mark.asyncio
async def test_v31_pdf_hyperlinks_bare_portfolio_and_no_social_fabrication() -> None:
    from app.services.resume_parser import validate_and_extract_resume

    open_pdf: Any = pymupdf.open
    doc: Any = open_pdf()
    page = doc.new_page()
    page.insert_text((40, 40), "Alex Synthetic", fontsize=12)
    contact_line = (
        "alex.synthetic@example.com | +1-202-555-0199 | Bengaluru, India | "
        "LinkedIn | GitHub | alexdev.in"
    )
    page.insert_text((40, 58), contact_line, fontsize=9.5)
    page.insert_text((40, 88), "SUMMARY", fontsize=10.5)
    page.insert_text(
        (40, 105),
        "Backend engineer building resilient data and API systems.",
        fontsize=9.5,
    )

    linkedin_rects = page.search_for("LinkedIn")
    github_rects = page.search_for("GitHub")
    assert linkedin_rects and github_rects
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": linkedin_rects[0],
            "uri": "https://www.linkedin.com/in/alex-synthetic",
        }
    )
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": github_rects[0],
            "uri": "https://github.com/alex-synthetic",
        }
    )
    pdf_bytes = bytes(doc.tobytes())
    doc.close()

    parsed_doc = validate_and_extract_resume(
        filename="synthetic_links.pdf",
        content_type="application/pdf",
        file_bytes=pdf_bytes,
    )
    extracted = await ResumeIntelligenceAgent().extract(parsed_doc.sections, parsed_doc.raw_text)
    assert extracted.candidate_name == "Alex Synthetic"
    assert extracted.contact_details.email == "alex.synthetic@example.com"
    assert extracted.contact_details.location == "Bengaluru, India"
    assert extracted.contact_details.linkedin == "https://www.linkedin.com/in/alex-synthetic"
    assert extracted.contact_details.github == "https://github.com/alex-synthetic"
    assert extracted.contact_details.portfolio == "https://alexdev.in"
    assert extracted.warnings == []

    # When social labels appear without URIs and only an email is given, do not fabricate links.
    plain_raw = "\n".join(
        [
            "Jordan Test",
            "jordan.test@example.com | LinkedIn | GitHub | Bengaluru, India",
            "SUMMARY",
            "Backend engineer working with Python and PostgreSQL.",
        ]
    )
    plain_extracted = await ResumeIntelligenceAgent().extract(
        split_into_sections(plain_raw), plain_raw
    )
    assert plain_extracted.contact_details.linkedin is None
    assert plain_extracted.contact_details.github is None
    assert plain_extracted.contact_details.portfolio is None
    assert len(plain_extracted.warnings) == 2


@pytest.mark.asyncio
async def test_v31_reupload_preserves_manual_links_unknown_records_and_updates_projects(
    client: AsyncClient,
) -> None:
    headers = await _register_and_auth_headers(client, f"v31_{uuid4().hex[:8]}@example.com")

    # Seed manual preferences, social links, and an unknown-provenance achievement record.
    seed_resp = await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "remote_preference": "remote",
            "desired_salary_min": 145000,
            "desired_salary_currency": "EUR",
            "work_authorization": "US Citizen",
            "contact_details": {
                "linkedin": "https://linkedin.com/in/manual-kept",
                "portfolio": "https://manual-portfolio.example.dev",
            },
            "achievements": [
                {
                    "title": "Legacy Unknown Award",
                    "description": "Manually curated historical note",
                }
            ],
        },
    )
    assert seed_resp.status_code == 200

    pdf_v1 = _build_pdf_from_lines(
        [
            "Taylor Morgan",
            "taylor@example.com | Bengaluru, India",
            "PROJECTS",
            "CareerPilot AI – Full-Stack RAG Platform",
            "Built initial document ingestion pipeline.",
        ]
    )
    up1 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("resume_v1.pdf", pdf_v1, "application/pdf")},
    )
    assert up1.status_code == 201

    pdf_v2 = _build_pdf_from_lines(
        [
            "Taylor Morgan",
            "taylor@example.com | Bengaluru, India",
            "PROJECTS",
            "CareerPilot AI – Full-Stack RAG Platform",
            "Re-architected hybrid chunking with pgvector retrieval and strict section metadata.",
        ]
    )
    up2 = await client.post(
        "/api/v1/resumes/upload",
        headers=headers,
        files={"file": ("resume_v2.pdf", pdf_v2, "application/pdf")},
    )
    assert up2.status_code == 201

    profile_resp = await client.get("/api/v1/profile", headers=headers)
    assert profile_resp.status_code == 200
    prof = profile_resp.json()

    assert prof["contact_details"]["linkedin"] == "https://linkedin.com/in/manual-kept"
    assert prof["contact_details"]["portfolio"] == "https://manual-portfolio.example.dev"
    assert prof["desired_salary_min"] == 145000
    assert prof["desired_salary_currency"] == "EUR"
    assert prof["work_authorization"] == "US Citizen"
    assert prof["remote_preference"] == "remote"
    assert [a["title"] for a in prof["achievements"]] == ["Legacy Unknown Award"]
    assert len(prof["projects"]) == 1
    assert "Re-architected hybrid chunking" in (prof["projects"][0]["description"] or "")
    assert prof["projects"][0]["dates"] is None


@pytest.mark.asyncio
async def test_v31_academic_abbreviations_not_treated_as_portfolio_or_contact_signal() -> None:
    from app.agents.resume_intelligence import _has_contact_signal_line

    assert not _has_contact_signal_line("B.Tech Computer Science")
    assert not _has_contact_signal_line("M.Tech in AI")
    assert not _has_contact_signal_line("B.Com Honors")
    assert _has_contact_signal_line("alexdev.in")

    deg_only_raw = "\n".join(
        [
            "B.Tech",
            "M.Tech",
            "B.Com",
            "Kiran Rao",
            "kiran.rao@example.com | Chennai, India",
            "EDUCATION",
            "M.Tech in Artificial Intelligence",
            "B.Tech in Computer Science",
            "State Technical University",
        ]
    )
    deg_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(deg_only_raw), deg_only_raw
    )
    assert deg_parsed.candidate_name == "Kiran Rao"
    assert deg_parsed.contact_details.portfolio is None

    mixed_raw = "\n".join(
        [
            "Kiran Rao",
            "B.Tech | M.Tech | B.Com | alexdev.in | kiran.rao@example.com",
            "SUMMARY",
            "Backend engineer focusing on Python services.",
        ]
    )
    mixed_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(mixed_raw), mixed_raw
    )
    assert mixed_parsed.contact_details.portfolio == "https://alexdev.in"


@pytest.mark.asyncio
async def test_v31_consecutive_one_line_experience_headers_without_blanks_or_bullets() -> None:
    raw = "\n".join(
        [
            "EXPERIENCE",
            "Senior Backend Engineer | Apex Corp | Jan 2024 – Dec 2024",
            "Platform Engineer | Horizon Systems | Feb 2023 – Dec 2023",
            "Backend Intern | Nimbus Labs | May 2022 – Jul 2022",
        ]
    )
    parsed = await ResumeIntelligenceAgent().extract(split_into_sections(raw), raw)

    assert len(parsed.experience) == 2
    assert len(parsed.internship_experience) == 1
    assert [(e.role, e.company, e.start_date, e.end_date) for e in parsed.experience] == [
        ("Senior Backend Engineer", "Apex Corp", "Jan 2024", "Dec 2024"),
        ("Platform Engineer", "Horizon Systems", "Feb 2023", "Dec 2023"),
    ]
    assert parsed.internship_experience[0].role == "Backend Intern"
    assert parsed.internship_experience[0].company == "Nimbus Labs"
    assert parsed.internship_experience[0].start_date == "May 2022"
    assert parsed.internship_experience[0].end_date == "Jul 2022"


@pytest.mark.asyncio
async def test_v31_pdf_icon_header_links_and_non_header_links_stay_scoped() -> None:
    from app.services.resume_parser import validate_and_extract_resume

    open_pdf: Any = pymupdf.open
    doc: Any = open_pdf()
    page = doc.new_page()
    # Name-only top block + unmatched icon-only rects immediately below it, before SUMMARY.
    page.insert_text((40, 40), "Meera Nair", fontsize=12)
    page.insert_text((40, 95), "SUMMARY", fontsize=10.5)
    page.insert_text((40, 112), "Data engineer building ETL workflows.", fontsize=9.5)
    page.insert_text((40, 260), "PROJECTS", fontsize=10.5)
    page.insert_text((40, 280), "Pipeline Orchestrator", fontsize=9.5)
    page.insert_text((40, 296), "Built DAG scheduling with Postgres.", fontsize=9.5)

    # Icon-only link hotspots in the header without anchor text
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(240, 32, 255, 46),
            "uri": "https://www.linkedin.com/in/meera-nair",
        }
    )
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(265, 32, 280, 46),
            "uri": "https://meeranair.dev",
        }
    )
    # Non-header clickable link on the project title inside PROJECTS section
    proj_rects = page.search_for("Pipeline Orchestrator")
    assert proj_rects
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": proj_rects[0],
            "uri": "https://github.com/example-org/pipeline-orchestrator",
        }
    )
    pdf_bytes = bytes(doc.tobytes())
    doc.close()

    parsed_doc = validate_and_extract_resume(
        filename="icon_and_project_links.pdf",
        content_type="application/pdf",
        file_bytes=pdf_bytes,
    )
    extracted = await ResumeIntelligenceAgent().extract(parsed_doc.sections, parsed_doc.raw_text)

    assert extracted.candidate_name == "Meera Nair"
    assert extracted.contact_details.linkedin == "https://www.linkedin.com/in/meera-nair"
    assert extracted.contact_details.portfolio == "https://meeranair.dev"
    # Project GitHub link outside header must not become contact_details.github.
    assert extracted.contact_details.github is None
    assert len(extracted.projects) == 1
    assert extracted.projects[0].name == "Pipeline Orchestrator"
    assert extracted.projects[0].link == "https://github.com/example-org/pipeline-orchestrator"


@pytest.mark.asyncio
async def test_v31_action_like_project_titles_and_periodless_detached_descriptions() -> None:
    raw = "\n".join(
        [
            "PROJECTS",
            "Automated Test Runner",
            "",
            "Engineered a high-throughput message broker with Kafka and Redis",
            "",
            "Created Content Moderation API",
            (
                "Developed an offline evaluation suite for deterministic schema validation "
                "across PDF inputs"
            ),
            "",
            "Built-In Tools Dashboard",
            "Implemented live telemetry widgets with WebSockets and React",
        ]
    )
    sections = split_into_sections(raw)
    parsed = await ResumeIntelligenceAgent().extract(sections, raw)

    assert [p.name for p in parsed.projects] == [
        "Automated Test Runner",
        "Created Content Moderation API",
        "Built-In Tools Dashboard",
    ]
    assert "high-throughput message broker" in (parsed.projects[0].description or "")
    assert "offline evaluation suite" in (parsed.projects[1].description or "")
    assert "live telemetry widgets" in (parsed.projects[2].description or "")

    chunks = chunk_resume_sections(sections, resume_id=uuid4(), resume_version=1)
    project_chunks = [c for c in chunks if c.section_name == "projects"]
    assert [c.chunk_metadata["project_title"] for c in project_chunks] == [
        p.name for p in parsed.projects
    ]


@pytest.mark.asyncio
async def test_v31_experience_descriptions_with_date_ranges_do_not_split_entries() -> None:
    one_line_raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Engineer | Apex Corp | Jan 2024 – Dec 2024",
            "Migrated 12 services from Jan 2024 to Dec 2024.",
            "Platform Engineer | Horizon Systems | Jan 2023 – Dec 2023",
            "Operated billing pipelines during Jan 2023 – Dec 2023",
        ]
    )
    one_line_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(one_line_raw), one_line_raw
    )
    assert len(one_line_parsed.experience) == 2
    assert one_line_parsed.experience[0].company == "Apex Corp"
    assert one_line_parsed.experience[0].role == "Backend Engineer"
    assert "Migrated 12 services from Jan 2024 to Dec 2024." in (
        one_line_parsed.experience[0].description or ""
    )
    assert one_line_parsed.experience[1].company == "Horizon Systems"
    assert "Operated billing pipelines during Jan 2023 – Dec 2023" in (
        one_line_parsed.experience[1].description or ""
    )

    multi_line_raw = "\n".join(
        [
            "INTERNSHIPS",
            "Cyber Security Intern (Offline)",
            "XpertIntern & Cyberous Pvt. Ltd.",
            "October 2026 to November 2026",
            "Completed security lab deliverables from October 2026 to November 2026.",
            "Data Analyst Intern",
            "Bluestock Fintech",
            "May 2026 to July 2026",
            "Analyzed mutual fund NAV datasets during May 2026 – July 2026",
        ]
    )
    multi_line_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(multi_line_raw), multi_line_raw
    )
    assert len(multi_line_parsed.internship_experience) == 2
    assert multi_line_parsed.internship_experience[0].company == "XpertIntern & Cyberous Pvt. Ltd."
    assert "October 2026 to November 2026" in (
        multi_line_parsed.internship_experience[0].description or ""
    )
    assert multi_line_parsed.internship_experience[1].company == "Bluestock Fintech"
    assert "May 2026 – July 2026" in (
        multi_line_parsed.internship_experience[1].description or ""
    )


@pytest.mark.asyncio
async def test_v31_date_first_multiline_header_and_prose_with_role_keywords() -> None:
    date_first_raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Engineer | Jan 2024 – Dec 2024",
            "Apex Corp",
            "Built and maintained backend APIs.",
        ]
    )
    date_first_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(date_first_raw), date_first_raw
    )
    assert len(date_first_parsed.experience) == 1
    item = date_first_parsed.experience[0]
    assert item.role == "Backend Engineer"
    assert item.company == "Apex Corp"
    assert item.start_date == "Jan 2024"
    assert item.end_date == "Dec 2024"
    assert "Built and maintained backend APIs." in (item.description or "")

    prose_role_raw = "\n".join(
        [
            "EXPERIENCE",
            "Platform Engineer | Horizon Systems | Jan 2024 – Dec 2024",
            "Led engineers, including 4 interns, from Jan 2024 to Dec 2024",
            "Managed analyst workflows across core microservices.",
        ]
    )
    prose_role_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(prose_role_raw), prose_role_raw
    )
    assert len(prose_role_parsed.experience) == 1
    assert len(prose_role_parsed.internship_experience) == 0
    assert prose_role_parsed.experience[0].company == "Horizon Systems"
    assert "Led engineers, including 4 interns, from Jan 2024 to Dec 2024" in (
        prose_role_parsed.experience[0].description or ""
    )


@pytest.mark.asyncio
async def test_v31_pipe_with_remote_or_hybrid_preserves_multiline_company_header() -> None:
    remote_raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Engineer | Remote | Jan 2024 – Dec 2024",
            "Apex Corp",
            "Built and maintained backend APIs.",
        ]
    )
    remote_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(remote_raw), remote_raw
    )
    assert len(remote_parsed.experience) == 1
    assert remote_parsed.experience[0].role == "Backend Engineer"
    assert remote_parsed.experience[0].company == "Apex Corp"
    assert remote_parsed.experience[0].location == "Remote"
    assert remote_parsed.experience[0].start_date == "Jan 2024"
    assert remote_parsed.experience[0].end_date == "Dec 2024"
    assert "Built and maintained backend APIs." in (remote_parsed.experience[0].description or "")

    hybrid_raw = "\n".join(
        [
            "EXPERIENCE",
            "Platform Engineer | Hybrid | Mar 2023 – Dec 2023",
            "CloudScale LLC",
            "Maintained event pipelines from Mar 2023 to Dec 2023.",
        ]
    )
    hybrid_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(hybrid_raw), hybrid_raw
    )
    assert len(hybrid_parsed.experience) == 1
    assert hybrid_parsed.experience[0].role == "Platform Engineer"
    assert hybrid_parsed.experience[0].company == "CloudScale LLC"
    assert hybrid_parsed.experience[0].location == "Hybrid"
    assert "Maintained event pipelines from Mar 2023 to Dec 2023." in (
        hybrid_parsed.experience[0].description or ""
    )


@pytest.mark.asyncio
async def test_v31_seniority_dash_suffixes_and_role_company_dash_headers() -> None:
    from app.agents.resume_intelligence import _has_complete_role_company_header

    assert not _has_complete_role_company_header(
        "Senior Backend Engineer - II | Remote | Jan 2024 – Dec 2024"
    )
    assert not _has_complete_role_company_header(
        "Software Engineer - Level 2 | Hybrid | Jan 2024 – Dec 2024"
    )
    assert not _has_complete_role_company_header(
        "Data Engineer - L3 | Jan 2024 – Dec 2024"
    )
    assert _has_complete_role_company_header("Backend Engineer - Apex Corp | Jan 2024 – Dec 2024")
    assert _has_complete_role_company_header("Backend Engineer at Apex Corp | Jan 2024 – Dec 2024")

    senior_raw = "\n".join(
        [
            "EXPERIENCE",
            "Senior Backend Engineer - II | Remote | Jan 2024 – Dec 2024",
            "Apex Corp",
            "Built backend APIs.",
        ]
    )
    senior_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(senior_raw), senior_raw
    )
    assert len(senior_parsed.experience) == 1
    item = senior_parsed.experience[0]
    assert item.role == "Senior Backend Engineer - II"
    assert item.company == "Apex Corp"
    assert item.location == "Remote"
    assert item.start_date == "Jan 2024"
    assert item.end_date == "Dec 2024"
    assert "Built backend APIs." in (item.description or "")

    dash_company_raw = "\n".join(
        [
            "EXPERIENCE",
            "Backend Engineer - Apex Corp | Jan 2024 – Dec 2024",
            "Built backend APIs.",
            "Backend Engineer at Apex Corp | Jan 2023 – Dec 2023",
            "Maintained distributed queues.",
        ]
    )
    dash_parsed = await ResumeIntelligenceAgent().extract(
        split_into_sections(dash_company_raw), dash_company_raw
    )
    assert len(dash_parsed.experience) == 2
    assert dash_parsed.experience[0].role == "Backend Engineer"
    assert dash_parsed.experience[0].company == "Apex Corp"
    assert "Built backend APIs." in (dash_parsed.experience[0].description or "")
    assert dash_parsed.experience[1].role == "Backend Engineer"
    assert dash_parsed.experience[1].company == "Apex Corp"
