"""Deterministic regression tests for resume sectioning, extraction, chunking, and mapping."""

from typing import Any
from uuid import UUID, uuid4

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
