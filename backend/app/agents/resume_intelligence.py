"""Resume Intelligence Agent: Groq/OpenAI structured extraction with grounded fallback."""

import json
import re
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger
from app.schemas.resume import (
    AchievementItemSchema,
    CertificationItemSchema,
    ContactDetailsSchema,
    EducationItemSchema,
    ExperienceItemSchema,
    ExtractedResumeSchema,
    ProjectItemSchema,
)
from app.services.resume_parser import ResumeSection

logger = get_logger(__name__)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{4}")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", re.I)
GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", re.I)
CGPA_RE = re.compile(
    r"(?:CGPA|GPA)\s*[:\-]?\s*(\d(?:\.\d{1,2})?(?:\s*/\s*(?:10|4(?:\.0)?))?)", re.I
)
YEAR_RE = re.compile(r"\b(20[0-3]\d|19[89]\d)\b")

KNOWN_LANGUAGES = [
    "Python",
    "TypeScript",
    "JavaScript",
    "Java",
    "C++",
    "C#",
    "C",
    "Go",
    "Rust",
    "SQL",
    "Kotlin",
    "Swift",
    "Ruby",
    "PHP",
    "Scala",
    "R",
    "Bash",
]
KNOWN_FRAMEWORKS = [
    "FastAPI",
    "Django",
    "Flask",
    "React",
    "Next.js",
    "Vite",
    "Node.js",
    "Express",
    "Spring Boot",
    "Angular",
    "Vue",
    "Tailwind CSS",
    "LangChain",
    "LangGraph",
    "PyTorch",
    "TensorFlow",
    "Scikit-learn",
    "Hugging Face",
    "Streamlit",
]
KNOWN_DATABASES = [
    "PostgreSQL",
    "Postgres",
    "pgvector",
    "MySQL",
    "SQLite",
    "MongoDB",
    "Redis",
    "Elasticsearch",
    "DynamoDB",
    "Cassandra",
    "Pinecone",
    "Qdrant",
    "Supabase",
]
KNOWN_AI_ML = [
    "RAG",
    "LLMs",
    "NLP",
    "Sentence Transformers",
    "Transformers",
    "Machine Learning",
    "Deep Learning",
    "Computer Vision",
    "Fine-tuning",
    "Prompt Engineering",
    "Vector Search",
    "Embeddings",
    "Generative AI",
    "AI Agents",
    "XGBoost",
]

SYSTEM_PROMPT = """You are the CareerPilot AI Resume Intelligence Agent.
Extract structured candidate information ONLY from the provided resume sections.

STRICT RULES:
1. Do NOT invent, assume, or fabricate any missing facts, dates, grades, skills, or roles.
2. If a field is not explicitly present in the resume text, return null or an empty list [].
3. For every education, experience, internship, project, certification, and achievement entry,
   preserve `source_section` (the section heading) and a concise verbatim `evidence_text` snippet.
4. Return valid JSON matching the exact schema keys:
   candidate_name, contact_details {email, phone, location, linkedin, github, portfolio},
   headline, summary, education, graduation_year, cgpa, programming_languages, frameworks,
   databases, ai_ml_skills, internship_experience, experience, projects, certifications,
   achievements."""


class ResumeIntelligenceAgent:
    """Extracts validated Pydantic candidate profile JSON from sectioned resume text."""

    async def extract(self, sections: list[ResumeSection], raw_text: str) -> ExtractedResumeSchema:
        """Run configured LLM extraction (Groq/OpenAI) or grounded heuristic fallback."""
        settings = get_settings()
        warnings: list[str] = []

        if settings.llm_provider == "groq" and settings.groq_api_key:
            try:
                return await self._extract_via_openai_compatible(
                    base_url="https://api.groq.com/openai/v1/chat/completions",
                    api_key=settings.groq_api_key,
                    model=settings.groq_model,
                    provider_name="groq",
                    sections=sections,
                    timeout=settings.llm_timeout_seconds,
                )
            except Exception as exc:
                logger.warning("groq_extraction_fallback", error_type=type(exc).__name__)
                warnings.append(
                    "Configured Groq LLM extraction was unavailable; deterministic parser used."
                )

        if settings.llm_provider == "openai" and settings.openai_api_key:
            try:
                return await self._extract_via_openai_compatible(
                    base_url="https://api.openai.com/v1/chat/completions",
                    api_key=settings.openai_api_key,
                    model=settings.openai_model,
                    provider_name="openai",
                    sections=sections,
                    timeout=settings.llm_timeout_seconds,
                )
            except Exception as exc:
                logger.warning("openai_extraction_fallback", error_type=type(exc).__name__)
                warnings.append(
                    "Configured OpenAI LLM extraction was unavailable; deterministic parser used."
                )

        return self._heuristic_extract(sections, raw_text, warnings=warnings)

    async def _extract_via_openai_compatible(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        provider_name: str,
        sections: list[ResumeSection],
        timeout: float,
    ) -> ExtractedResumeSchema:
        section_payload = "\n\n".join(
            f"### SECTION [{s.canonical_name}] ({s.original_heading})\n{s.content}"
            for s in sections
        )
        request_body = {
            "model": model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        "Extract structured JSON from the following resume sections:\n\n"
                        f"<resume_sections>\n{section_payload}\n</resume_sections>"
                    ),
                },
            ],
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(base_url, headers=headers, json=request_body)
            response.raise_for_status()
            data = response.json()

        raw_content = data["choices"][0]["message"]["content"]
        parsed_json: dict[str, Any] = json.loads(raw_content)
        parsed_json["extraction_provider"] = provider_name
        return ExtractedResumeSchema.model_validate(parsed_json)

    def _heuristic_extract(
        self,
        sections: list[ResumeSection],
        raw_text: str,
        *,
        warnings: list[str] | None = None,
    ) -> ExtractedResumeSchema:
        """Deterministic grounded parser preserving section evidence without LLM hallucination."""
        by_name: dict[str, list[ResumeSection]] = {}
        for sec in sections:
            by_name.setdefault(sec.canonical_name, []).append(sec)

        header_text = "\n".join(s.content for s in by_name.get("header", []))
        candidate_name = _extract_candidate_name(header_text or raw_text)
        contact = _extract_contact_details(header_text or raw_text)

        summary_text = "\n".join(s.content for s in by_name.get("summary", [])) or None
        education_items = _extract_education(by_name.get("education", []))

        grad_year = next(
            (item.graduation_year for item in education_items if item.graduation_year), None
        )
        if grad_year is None and by_name.get("education"):
            years = [int(y) for y in YEAR_RE.findall(by_name["education"][0].content)]
            grad_year = max(years) if years else None

        cgpa = next((item.cgpa for item in education_items if item.cgpa), None)
        if cgpa is None:
            cgpa_match = CGPA_RE.search(raw_text)
            cgpa = cgpa_match.group(1).strip() if cgpa_match else None

        skills_corpus = "\n".join(s.content for s in by_name.get("skills", [])) or raw_text
        programming_languages = _match_keywords(skills_corpus, KNOWN_LANGUAGES)
        frameworks = _match_keywords(skills_corpus, KNOWN_FRAMEWORKS)
        databases = _match_keywords(skills_corpus, KNOWN_DATABASES)
        ai_ml_skills = _match_keywords(raw_text, KNOWN_AI_ML)

        internships = _extract_experience(by_name.get("internships", []), force_internship=True)
        work_exp = _extract_experience(by_name.get("experience", []), force_internship=False)
        for item in list(work_exp):
            if item.is_internship:
                internships.append(item)

        projects = _extract_projects(by_name.get("projects", []))
        certifications = _extract_certifications(by_name.get("certifications", []))
        achievements = _extract_achievements(by_name.get("achievements", []))

        return ExtractedResumeSchema(
            candidate_name=candidate_name,
            contact_details=contact,
            summary=summary_text,
            education=education_items,
            graduation_year=grad_year,
            cgpa=cgpa,
            programming_languages=programming_languages,
            frameworks=frameworks,
            databases=databases,
            ai_ml_skills=ai_ml_skills,
            internship_experience=internships,
            experience=work_exp,
            projects=projects,
            certifications=certifications,
            achievements=achievements,
            extraction_provider="heuristic",
            warnings=warnings or [],
        )


def _extract_candidate_name(text: str) -> str | None:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if EMAIL_RE.search(line) or PHONE_RE.search(line) or "http" in line.lower():
            continue
        words = line.split()
        if 1 <= len(words) <= 4 and all(
            w.replace(".", "").replace("-", "").isalpha() for w in words
        ):
            return line
    return None


def _extract_contact_details(text: str) -> ContactDetailsSchema:
    email_match = EMAIL_RE.search(text)
    phone_match = PHONE_RE.search(text)
    linkedin_match = LINKEDIN_RE.search(text)
    github_match = GITHUB_RE.search(text)
    return ContactDetailsSchema(
        email=email_match.group(0) if email_match else None,
        phone=phone_match.group(0).strip() if phone_match else None,
        linkedin=linkedin_match.group(0) if linkedin_match else None,
        github=github_match.group(0) if github_match else None,
    )


def _match_keywords(text: str, candidates: list[str]) -> list[str]:
    found: list[str] = []
    for kw in candidates:
        escaped = re.escape(kw)
        pattern = re.compile(rf"(?<!\w){escaped}(?!\w)", re.I)
        if pattern.search(text):
            found.append(kw)
    return found


def _split_blocks(content: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            if current:
                blocks.append(current)
                current = []
        else:
            current.append(stripped)
    if current:
        blocks.append(current)
    return blocks


def _extract_education(sections: list[ResumeSection]) -> list[EducationItemSchema]:
    items: list[EducationItemSchema] = []
    for sec in sections:
        for block in _split_blocks(sec.content):
            joined = "\n".join(block)
            years = [int(y) for y in YEAR_RE.findall(joined)]
            cgpa_match = CGPA_RE.search(joined)
            items.append(
                EducationItemSchema(
                    institution=block[0],
                    degree=block[1] if len(block) > 1 else None,
                    graduation_year=max(years) if years else None,
                    cgpa=cgpa_match.group(1).strip() if cgpa_match else None,
                    evidence_text=joined[:400],
                    source_section=sec.original_heading,
                )
            )
    return items


def _extract_experience(
    sections: list[ResumeSection], *, force_internship: bool
) -> list[ExperienceItemSchema]:
    items: list[ExperienceItemSchema] = []
    for sec in sections:
        for block in _split_blocks(sec.content):
            header = block[0]
            bullets = [line.lstrip("•-* ").strip() for line in block[1:] if line.strip()]
            is_intern = force_internship or ("intern" in header.lower())
            company = header
            role = None
            if " - " in header:
                parts = header.split(" - ", 1)
                role, company = parts[0].strip(), parts[1].strip()
            elif " at " in header.lower():
                parts = re.split(r"\s+at\s+", header, maxsplit=1, flags=re.I)
                role, company = parts[0].strip(), parts[1].strip()
            items.append(
                ExperienceItemSchema(
                    company=company,
                    role=role,
                    is_internship=is_intern,
                    bullets=bullets,
                    evidence_text="\n".join(block)[:500],
                    source_section=sec.original_heading,
                )
            )
    return items


def _extract_projects(sections: list[ResumeSection]) -> list[ProjectItemSchema]:
    items: list[ProjectItemSchema] = []
    all_tech = KNOWN_LANGUAGES + KNOWN_FRAMEWORKS + KNOWN_DATABASES + KNOWN_AI_ML
    for sec in sections:
        for block in _split_blocks(sec.content):
            joined = "\n".join(block)
            bullets = [line.lstrip("•-* ").strip() for line in block[1:] if line.strip()]
            items.append(
                ProjectItemSchema(
                    name=block[0].lstrip("•-* ").strip(),
                    description=bullets[0] if bullets else None,
                    technologies=_match_keywords(joined, all_tech),
                    bullets=bullets,
                    evidence_text=joined[:500],
                    source_section=sec.original_heading,
                )
            )
    return items


def _extract_certifications(sections: list[ResumeSection]) -> list[CertificationItemSchema]:
    items: list[CertificationItemSchema] = []
    for sec in sections:
        for line in sec.content.splitlines():
            clean = line.lstrip("•-* ").strip()
            if not clean:
                continue
            year_match = YEAR_RE.search(clean)
            items.append(
                CertificationItemSchema(
                    name=clean,
                    year=year_match.group(1) if year_match else None,
                    evidence_text=clean,
                    source_section=sec.original_heading,
                )
            )
    return items


def _extract_achievements(sections: list[ResumeSection]) -> list[AchievementItemSchema]:
    items: list[AchievementItemSchema] = []
    for sec in sections:
        for line in sec.content.splitlines():
            clean = line.lstrip("•-* ").strip()
            if not clean:
                continue
            items.append(
                AchievementItemSchema(
                    title=clean,
                    evidence_text=clean,
                    source_section=sec.original_heading,
                )
            )
    return items
