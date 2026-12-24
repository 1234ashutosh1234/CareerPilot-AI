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
    LeadershipItemSchema,
    ProjectItemSchema,
)
from app.services.resume_parser import (
    ResumeSection,
    extract_project_title,
    split_multi_entry_line,
    split_project_blocks,
)

logger = get_logger(__name__)

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)\d{3}[\s.-]?\d{4}")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?", re.I)
GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_-]+/?", re.I)
URL_RE = re.compile(
    r"(?:https?://\S+|(?:www\.)?(?:github|gitlab|bitbucket)\.[A-Za-z]{2,}/\S+)",
    re.I,
)
_BARE_DOMAIN_RE = re.compile(
    r"(?<![A-Za-z0-9@._-])"
    r"(?:www\.)?"
    r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
    r"\.(?:in|dev|io|me|co|org|net|com|ai|tech|app|site|xyz|studio|design|cloud|page|pro|uk|us|ca|de|au))"
    r"(?:/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]*)?"
    r"(?![A-Za-z0-9._-])",
    re.I,
)
_NON_PORTFOLIO_DOMAINS = {
    "linkedin.com",
    "www.linkedin.com",
    "github.com",
    "www.github.com",
    "gitlab.com",
    "bitbucket.org",
    "gmail.com",
    "yahoo.com",
    "outlook.com",
    "hotmail.com",
    "icloud.com",
    "live.com",
    "proton.me",
    "protonmail.com",
    "coursera.org",
    "udemy.com",
    "edx.org",
    "deeplearning.ai",
    "huggingface.co",
    "kaggle.com",
}
_NON_PORTFOLIO_ABBREV_RE = re.compile(
    r"^(?:[bm]\.(?:tech|com|e|ed|sc|des|arch)|ph\.d|v\d+(?:\.\d+)*)$",
    re.I,
)
CGPA_RE = re.compile(
    r"(?:CGPA|GPA)\s*[:\-]?\s*(\d(?:\.\d{1,2})?(?:\s*/\s*(?:10|4(?:\.0)?))?)",
    re.I,
)
YEAR_RE = re.compile(r"\b(20[0-3]\d|19[89]\d)\b")
EXPECTED_YEAR_RE = re.compile(
    r"\b(?:expected(?:\s+graduation)?|graduation(?:\s+year)?|graduating)\s*[:\-]?\s*"
    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+)?"
    r"(20[0-3]\d)\b",
    re.I,
)
_DATE_TOKEN = (
    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|"
    r"(?:spring|summer|fall|autumn|winter)\s+\d{4}|\d{4}[-/]\d{1,2}|\d{1,2}/\d{4}|\d{4})"
)
DATE_RANGE_RE = re.compile(
    rf"\b({_DATE_TOKEN})\s*[-–—·]+\s*({_DATE_TOKEN}|present|current|ongoing)\b",
    re.I,
)
DATE_RANGE_TO_RE = re.compile(
    rf"\b({_DATE_TOKEN})\s+to\s+({_DATE_TOKEN}|present|current|ongoing)\b",
    re.I,
)
SINGLE_DATE_RE = re.compile(rf"\b({_DATE_TOKEN})\b", re.I)
_BULLET_STRIP_RE = re.compile(r"^\s*(?:[•●▪▫◦\-*–—]|\d+[.)]|\[\d+\])\s+")
_DEGREE_LINE_RE = re.compile(
    r"\b(?:bachelor(?:'s)?(?:\s+of\s+[a-z&.]+)?|master(?:'s)?(?:\s+of\s+[a-z&.]+)?|"
    r"doctor\s+of\s+[a-z&.]+|associate(?:'s)?(?:\s+of\s+[a-z&.]+)?|"
    r"b\.?\s*tech|b\.?\s*e\.?|b\.?\s*sc\.?|b\.?\s*s\.?|b\.?\s*a\.?|b\.?\s*com\.?|b\.?\s*c\.?\s*a\.?|"
    r"m\.?\s*tech|m\.?\s*e\.?|m\.?\s*sc\.?|m\.?\s*s\.?|m\.?\s*b\.?\s*a\.?|m\.?\s*c\.?\s*a\.?|"
    r"ph\.?\s*d\.?|diploma|class\s+(?:xii|xi|x|12th|10th)|"
    r"higher\s+secondary|senior\s+secondary|hsc|ssc)\b",
    re.I,
)
_INSTITUTION_HINT_RE = re.compile(
    r"\b(?:university|institute|college|school|academy|polytechnic|"
    r"iit|nit|iiit|bits|vit|mit)\b",
    re.I,
)
_CERT_TIER_WORDS = {
    "associate",
    "professional",
    "specialty",
    "foundational",
    "fundamentals",
    "practitioner",
    "expert",
    "developer",
    "architect",
    "administrator",
    "engineer",
    "elite",
    "silver",
    "gold",
    "bronze",
    "topper",
    "distinction",
    "honors",
}
_KNOWN_VENDOR_PREFIX_RE = re.compile(
    r"^(?:microsoft|oracle|nptel|aws|amazon|azure|google|gcp|ibm|meta|cisco|comptia|"
    r"coursera|udemy|edx|databricks|snowflake|salesforce|red\s+hat|linux\s+foundation)\b",
    re.I,
)
_EXPLICIT_CERT_ISSUER_RE = re.compile(
    r"^(?:coursera|udemy|edx|nptel|deeplearning\.ai|udacity|pluralsight|datacamp|"
    r"linkedin\s+learning|microsoft(?:\s+learn)?|aws(?:\s+academy)?|amazon(?:\s+web\s+services)?|"
    r"google(?:\s+cloud)?|gcp|oracle|cisco|comptia|freecodecamp|ibm|meta|databricks|snowflake)$|"
    r"\b(?:university|institute|college|academy|school|foundation|labs?|iit|nit|iiit)\b",
    re.I,
)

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
1. Do NOT invent, assume, or fabricate missing facts, dates, URLs, issuers, grades, or roles.
2. If a field is not explicitly present in the resume text, return null or an empty list [].
3. For every education, experience, internship, project, certification, achievement, and
   leadership entry, preserve `source_section` and a concise verbatim `evidence_text` snippet.
4. Return valid JSON matching the exact schema keys:
   candidate_name, contact_details {email, phone, location, linkedin, github, portfolio},
   headline, summary, education, graduation_year, cgpa, programming_languages, frameworks,
   databases, ai_ml_skills, internship_experience, experience, projects, certifications,
   achievements, leadership."""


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

        has_structured_sections = any(s.canonical_name != "header" for s in sections)
        header_text = "\n".join(s.content for s in by_name.get("header", []))
        candidate_name = _extract_candidate_name(header_text or raw_text)
        contact = _extract_contact_details(
            header_text or raw_text,
            allow_location=bool(header_text),
            has_structured_sections=has_structured_sections,
        )
        extraction_warnings = list(warnings or [])
        header_scope = header_text or "\n".join(
            _extract_bounded_header_lines(
                raw_text,
                candidate_name=candidate_name,
                has_structured_sections=has_structured_sections,
            )
        )
        if header_scope:
            if contact.linkedin is None and re.search(r"\blinkedin\b", header_scope, re.I):
                extraction_warnings.append(
                    "Header references LinkedIn without an extractable profile URL; "
                    "link left empty."
                )
            if contact.github is None and re.search(r"\bgithub\b", header_scope, re.I):
                extraction_warnings.append(
                    "Header references GitHub without an extractable profile URL; link left empty."
                )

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
        raw_work_exp = _extract_experience(by_name.get("experience", []), force_internship=False)
        work_exp: list[ExperienceItemSchema] = []
        for item in raw_work_exp:
            if item.is_internship and item.employment_type != "full_time":
                internships.append(item)
            else:
                work_exp.append(item)

        projects = _extract_projects(by_name.get("projects", []))
        certifications = _extract_certifications(by_name.get("certifications", []))
        achievements = _extract_achievements(by_name.get("achievements", []))
        leadership = _extract_leadership(by_name.get("leadership", []))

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
            leadership=leadership,
            extraction_provider="heuristic",
            warnings=extraction_warnings,
        )


def _extract_candidate_name(text: str) -> str | None:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if (
            EMAIL_RE.search(line)
            or PHONE_RE.search(line)
            or "http" in line.lower()
            or _DEGREE_LINE_RE.search(line)
            or _extract_valid_bare_domains(line)
        ):
            continue
        words = line.split()
        if 1 <= len(words) <= 4 and all(
            w.replace(".", "").replace("-", "").isalpha() for w in words
        ):
            return line
    return None


_BARE_CONTACT_LABEL_RE = re.compile(
    r"^(?:linkedin|github|portfolio|website|blog|email|e-mail|phone|mobile|links?)$",
    re.I,
)


_HEADER_PROSE_CLAUSE_RE = re.compile(
    r"\b(?:is|am|are|was|were|have|has|had|lives?|living|resides?|residing|"
    r"stays?|staying|hailing|built|building|developed|developing|designed|"
    r"worked|working|created|seeking|experienced|passionate|dedicated|"
    r"aspiring|teams|application|with|across|between)\b",
    re.I,
)


def _extract_valid_bare_domains(line: str) -> list[str]:
    """Return bare domain tokens in line excluding emails, non-portfolio hosts, and degree forms."""
    masked = EMAIL_RE.sub(" ", line)
    masked = URL_RE.sub(" ", masked)
    masked = LINKEDIN_RE.sub(" ", masked)
    masked = GITHUB_RE.sub(" ", masked)
    found: list[str] = []
    for match in _BARE_DOMAIN_RE.finditer(masked):
        raw_domain = match.group(0).strip(".,);]")
        host = raw_domain.split("/", 1)[0].lower()
        first_label = host.split(".", 1)[0]
        if host in _NON_PORTFOLIO_DOMAINS or _NON_PORTFOLIO_ABBREV_RE.fullmatch(host):
            continue
        if len(first_label) < 2 and not raw_domain.lower().startswith("www."):
            continue
        found.append(raw_domain)
    return found


def _extract_bare_portfolio_domain(lines: list[str]) -> str | None:
    for line in lines:
        for raw_domain in _extract_valid_bare_domains(line):
            return (
                raw_domain
                if raw_domain.lower().startswith(("http://", "https://"))
                else f"https://{raw_domain}"
            )
    return None


def _has_contact_signal_line(line: str) -> bool:
    return bool(
        "|" in line
        or "@" in line
        or "http" in line.lower()
        or PHONE_RE.search(line)
        or re.match(r"^location\s*:", line, re.I)
        or _extract_valid_bare_domains(line)
    )


def _extract_bounded_header_lines(
    text: str, *, candidate_name: str | None, has_structured_sections: bool
) -> list[str]:
    max_lines = 4 if has_structured_sections else 3
    header_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if candidate_name and line == candidate_name:
            continue
        has_contact_signal = _has_contact_signal_line(line)
        if re.match(r"^\s*[•●▪▫◦\-*–—]\s+", raw_line):
            break
        if not has_contact_signal and (
            _LOCATION_PROSE_PREFIX_RE.match(line)
            or _HEADER_PROSE_CLAUSE_RE.search(line)
            or line.endswith(".")
        ):
            break
        header_lines.append(line)
        if len(header_lines) >= max_lines:
            break
    return header_lines


def _extract_contact_details(
    text: str, *, allow_location: bool = True, has_structured_sections: bool = True
) -> ContactDetailsSchema:
    email_match = EMAIL_RE.search(text)
    phone_match = PHONE_RE.search(text)
    linkedin_match = LINKEDIN_RE.search(text)
    github_match = GITHUB_RE.search(text)

    candidate_name = _extract_candidate_name(text)
    bounded_lines = _extract_bounded_header_lines(
        text,
        candidate_name=candidate_name,
        has_structured_sections=has_structured_sections,
    )

    portfolio: str | None = None
    for url_match in URL_RE.finditer(text):
        url = url_match.group(0).rstrip(".,);]")
        lower_url = url.lower()
        if "linkedin.com" in lower_url or "github.com" in lower_url:
            continue
        if lower_url.startswith(("http://", "https://")):
            portfolio = url
            break
    if portfolio is None:
        portfolio = _extract_bare_portfolio_domain(bounded_lines)

    location: str | None = None
    if allow_location:
        for line_idx, line in enumerate(bounded_lines):
            has_header_cue = _has_contact_signal_line(line)
            if not has_structured_sections and not has_header_cue:
                continue
            if has_structured_sections and not has_header_cue and line_idx >= 2:
                continue
            for raw_seg in line.split("|"):
                seg = EMAIL_RE.sub("", raw_seg)
                seg = PHONE_RE.sub("", seg)
                seg = URL_RE.sub("", seg)
                seg = LINKEDIN_RE.sub("", seg)
                seg = GITHUB_RE.sub("", seg)
                for bare_domain in _extract_valid_bare_domains(seg):
                    seg = seg.replace(bare_domain, "")
                seg = seg.strip(" ,|-–—•·()")
                if not seg or _BARE_CONTACT_LABEL_RE.fullmatch(seg):
                    continue
                if _looks_like_location(seg):
                    location = re.sub(r"^location\s*:\s*", "", seg, flags=re.I).strip()
                    break
            if location:
                break

    return ContactDetailsSchema(
        email=email_match.group(0) if email_match else None,
        phone=phone_match.group(0).strip() if phone_match else None,
        location=location,
        linkedin=linkedin_match.group(0) if linkedin_match else None,
        github=github_match.group(0) if github_match else None,
        portfolio=portfolio,
    )


def _match_keywords(text: str, candidates: list[str]) -> list[str]:
    found: list[str] = []
    for kw in candidates:
        escaped = re.escape(kw)
        pattern = re.compile(
            rf"(?<![\w+#])(?<![A-Za-z]\.){escaped}(?![\w+#])(?!\.[A-Za-z])",
            re.I,
        )
        if pattern.search(text):
            found.append(kw)
    return found


def _strip_bullet(line: str) -> str:
    return _BULLET_STRIP_RE.sub("", line.strip()).strip()


def _is_bullet_line(line: str) -> bool:
    return bool(re.match(r"^\s*[•●▪▫◦\-*–—]\s+\S+", line))


def _dedupe_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in values:
        clean = item.strip()
        if not clean:
            continue
        lowered = clean.lower()
        if lowered not in seen:
            seen.add(lowered)
            result.append(clean)
    return result


def _extract_date_range(text: str) -> tuple[str | None, str | None, str | None]:
    for pattern in (DATE_RANGE_RE, DATE_RANGE_TO_RE):
        match = pattern.search(text)
        if match:
            return match.group(1).strip(), match.group(2).strip(), match.group(0)
    return None, None, None


_COMPANY_SUFFIX_RE = re.compile(
    r"\b(?:inc|incorporated|llc|llp|ltd|limited|corp|corporation|gmbh|pvt\.?\s*ltd|plc|co)\b\.?",
    re.I,
)
_COMPANY_NAME_HINT_RE = re.compile(
    r"\b(?:labs?|systems?|technologies|solutions?|services?|software|studios?|ventures?|"
    r"analytics|consulting|digital|networks?|robotics|computing|dynamics|group)\b",
    re.I,
)
_EXPERIENCE_ROLE_WORDS_RE = re.compile(
    r"\b(?:intern|internship|engineer|developer|architect|analyst|manager|lead|"
    r"designer|fellow|assistant|researcher|co[\s-]?founder|founder|cto|ceo|cfo|coo|vp|"
    r"member\s+of\s+technical\s+staff|postdoc|instructor|lecturer|professor|"
    r"programmer|technician|officer|coordinator|consultant|scientist|specialist|"
    r"associate|trainee|director)\b",
    re.I,
)
_CERT_EXAM_CODE_RE = re.compile(r"^(?=.*\d)[A-Z0-9][A-Z0-9\-/.]{1,19}$", re.I)


_LOCATION_PROSE_PREFIX_RE = re.compile(
    r"^(?:lives?|living|resides?|residing|stays?|staying|hailing|born|raised|"
    r"built|building|developed|developing|designed|created|engineered|implemented|"
    r"deployed|worked|working|led|managed|based|located|headquartered|serving|"
    r"operating|available|relocating|studying|pursuing|graduating|graduated|"
    r"completed|learned|passionate|seeking|looking|interested|experienced|"
    r"from|in|at|on|for|with|using|via|across|near)\b",
    re.I,
)
_LOCATION_PROSE_CONNECTOR_RE = re.compile(
    r"\b(?:in|at|from|with|across|near|for|to|of|an|the|and|my|our|"
    r"lives?|living|built|developed|worked|working|teams|application)\b",
    re.I,
)


def _looks_like_location(segment: str) -> bool:
    candidate = re.sub(r"^location\s*:\s*", "", segment.strip(), flags=re.I).strip()
    if not candidate or len(candidate) > 60:
        return False
    if _BARE_CONTACT_LABEL_RE.fullmatch(candidate):
        return False
    if "&" in candidate:
        return False
    if re.search(
        r"\b(?:leadership|certifications?|achievements?|projects?|experience|"
        r"internships?|education|skills|awards?|summary)\b",
        candidate,
        re.I,
    ):
        return False
    if _DEGREE_LINE_RE.search(candidate) or CGPA_RE.search(candidate) or YEAR_RE.search(candidate):
        return False
    if _INSTITUTION_HINT_RE.search(candidate) or "http" in candidate.lower() or "@" in candidate:
        return False
    if re.match(r"^location\s*:", segment.strip(), re.I):
        return True
    if _LOCATION_PROSE_PREFIX_RE.match(candidate) or _LOCATION_PROSE_CONNECTOR_RE.search(candidate):
        return False
    if (
        _COMPANY_SUFFIX_RE.search(candidate)
        or _EXPERIENCE_ROLE_WORDS_RE.search(candidate)
        or _COMPANY_NAME_HINT_RE.search(candidate)
    ):
        return False
    if candidate.lower() in {"remote", "hybrid", "onsite", "on-site"}:
        return True
    parts = [p.strip() for p in candidate.split(",") if p.strip()]
    return len(parts) in {2, 3} and all(
        len(p.split()) <= 3 and p[0].isupper() for p in parts
    )


def _looks_like_single_city_segment(segment: str) -> bool:
    candidate = re.sub(r"^location\s*:\s*", "", segment.strip(), flags=re.I).strip()
    if not candidate or len(candidate) > 40 or "," in candidate:
        return False
    if any(ch.isdigit() for ch in candidate) or "@" in candidate or "http" in candidate.lower():
        return False
    if (
        _COMPANY_SUFFIX_RE.search(candidate)
        or _INSTITUTION_HINT_RE.search(candidate)
        or _EXPERIENCE_ROLE_WORDS_RE.search(candidate)
        or _DEGREE_LINE_RE.search(candidate)
    ):
        return False
    words = candidate.split()
    return 1 <= len(words) <= 3 and candidate[0].isupper()


def _split_trailing_location(text: str) -> tuple[str, str | None]:
    if "," not in text:
        return text.strip(), None
    if _COMPANY_SUFFIX_RE.search(text.strip()):
        head_check, tail_check = text.rsplit(",", 1)
        if _COMPANY_SUFFIX_RE.fullmatch(tail_check.strip()):
            return text.strip(), None
    head, tail = text.rsplit(",", 1)
    tail_clean = tail.strip()
    if _COMPANY_SUFFIX_RE.search(tail_clean):
        return text.strip(), None
    if "," in head:
        head2, city = head.rsplit(",", 1)
        loc_candidate = f"{city.strip()}, {tail_clean}"
        if _looks_like_location(loc_candidate):
            return head2.strip(), loc_candidate
    if tail_clean.lower() in {"india", "usa", "uk", "canada", "germany", "singapore", "remote"} or (
        len(tail_clean) == 2 and tail_clean.isupper()
    ):
        if "," in head:
            inst_part, city_part = head.rsplit(",", 1)
            return inst_part.strip(), f"{city_part.strip()}, {tail_clean}"
        return head.strip(), tail_clean
    return text.strip(), None


def _split_education_blocks(content: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []

    def _has_degree_or_grade(lines: list[str]) -> bool:
        joined = "\n".join(lines)
        return bool(_DEGREE_LINE_RE.search(joined) or CGPA_RE.search(joined))

    raw_lines = content.splitlines()
    for idx, raw in enumerate(raw_lines):
        line = raw.strip()
        if not line:
            if current:
                blocks.append(current)
                current = []
            continue

        # Peek at the next non-empty line before a blank line to detect standalone university lines.
        next_in_block: str | None = None
        for upcoming in raw_lines[idx + 1 :]:
            u = upcoming.strip()
            if not u:
                break
            next_in_block = u
            break

        next_has_degree = bool(next_in_block and _DEGREE_LINE_RE.search(next_in_block))
        current_has_institution = any(_INSTITUTION_HINT_RE.search(item) for item in current)
        current_has_degree = any(_DEGREE_LINE_RE.search(item) for item in current)
        current_has_university = any("university" in item.lower() for item in current)
        is_affiliated_univ_line = (
            "university" in line.lower()
            and not _DEGREE_LINE_RE.search(line)
            and not current_has_university
            and not next_has_degree
        )
        starts_consecutive_degree_record = bool(
            current
            and current_has_institution
            and current_has_degree
            and _DEGREE_LINE_RE.search(line)
        )

        if starts_consecutive_degree_record or (
            current
            and current_has_institution
            and _has_degree_or_grade(current)
            and _INSTITUTION_HINT_RE.search(line)
            and not re.match(r"^(?:affiliated\s+to|university\s*:)", line, re.I)
            and not _DEGREE_LINE_RE.search(line)
            and not is_affiliated_univ_line
        ):
            blocks.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append(current)
    return blocks


_DEGREE_HEAD_RE = (
    r"(?:"
    r"(?:bachelor|master|doctor)(?:'s)?\s+of\s+"
    r"(?:technology|engineering|science|arts|commerce|business\s+administration|"
    r"computer\s+applications|philosophy)|"
    r"associate(?:'s)?\s+of\s+[a-z&.]+|"
    r"b\.?\s*tech|b\.?\s*e\.?|b\.?\s*sc\.?|b\.?\s*s\.?|b\.?\s*a\.?|b\.?\s*com\.?|b\.?\s*c\.?\s*a\.?|"
    r"m\.?\s*tech|m\.?\s*e\.?|m\.?\s*sc\.?|m\.?\s*s\.?|m\.?\s*b\.?\s*a\.?|m\.?\s*c\.?\s*a\.?|"
    r"ph\.?\s*d\.?|bachelor(?:'s)?|master(?:'s)?|diploma|"
    r"class\s+(?:xii|xi|x|12th|10th)|higher\s+secondary|senior\s+secondary|hsc|ssc"
    r")"
)


def _clean_degree_field(raw_field: str) -> str:
    cleaned = re.sub(r"\(\s*\)$", "", raw_field.strip()).strip(" ,-–—:")
    if cleaned.startswith("(") and cleaned.endswith(")") and cleaned.count("(") == 1:
        cleaned = cleaned[1:-1].strip()
    return cleaned


def _split_degree_and_field(segment: str) -> tuple[str | None, str | None]:
    clean = re.sub(r"\s+", " ", segment).strip(" ,|-–—")
    if not clean or not _DEGREE_LINE_RE.search(clean):
        return None, None
    # Strip trailing graduation/date/CGPA noise from a mixed degree line.
    clean = EXPECTED_YEAR_RE.sub("", clean)
    clean = CGPA_RE.sub("", clean)
    clean = DATE_RANGE_RE.sub("", clean)
    clean = DATE_RANGE_TO_RE.sub("", clean)
    clean = re.sub(r"\b(?:graduation\s+year|expected)\b.*", "", clean, flags=re.I)
    clean = clean.strip(" ,|-–—:")
    if not clean or not _DEGREE_LINE_RE.search(clean):
        return None, None

    comma_match = re.match(
        rf"^({_DEGREE_HEAD_RE})\s*,\s*(.+)$",
        clean,
        re.I,
    )
    if comma_match:
        candidate_field = _clean_degree_field(comma_match.group(2))
        if candidate_field and not YEAR_RE.fullmatch(candidate_field):
            return comma_match.group(1).strip(), candidate_field
        return comma_match.group(1).strip(), None

    in_match = re.match(
        rf"^({_DEGREE_HEAD_RE})\s+"
        r"(?:in|of(?!\s+(?:technology|engineering|science|arts|commerce|philosophy|"
        r"business\s+administration|computer\s+applications)\b))\s+(.+)$",
        clean,
        re.I,
    )
    if in_match:
        cleaned_field = _clean_degree_field(in_match.group(2))
        return in_match.group(1).strip(), (cleaned_field or None)

    paren_match = re.match(
        rf"^({_DEGREE_HEAD_RE})\s*(?:\(([^)]+)\)|[-–—:]\s*(.+))$",
        clean,
        re.I,
    )
    if paren_match:
        field_val = (paren_match.group(2) or paren_match.group(3) or "").strip()
        return paren_match.group(1).strip(), (field_val or None)

    return clean, None


def _extract_education(sections: list[ResumeSection]) -> list[EducationItemSchema]:
    items: list[EducationItemSchema] = []
    for sec in sections:
        for block in _split_education_blocks(sec.content):
            joined = "\n".join(block)
            expected_match = EXPECTED_YEAR_RE.search(joined)
            _, range_end, _ = _extract_date_range(joined)
            years = [int(y) for y in YEAR_RE.findall(joined)]
            grad_year: int | None = None
            if expected_match:
                grad_year = int(expected_match.group(1))
            elif range_end and YEAR_RE.search(range_end):
                grad_year = int(YEAR_RE.search(range_end).group(1))  # type: ignore[union-attr]
            elif years:
                grad_year = max(years)

            cgpa_match = CGPA_RE.search(joined)
            cgpa = cgpa_match.group(1).strip() if cgpa_match else None

            institution = ""
            university: str | None = None
            degree: str | None = None
            field_of_study: str | None = None
            location: str | None = None

            segments = [
                seg.strip()
                for line in block
                for seg in line.split("|")
                if seg.strip()
            ]
            for seg in segments:
                univ_label = re.match(
                    r"^(?:affiliated\s+to|university)\s*[:\-]?\s*(.+)$", seg, re.I
                )
                if univ_label and "university" in univ_label.group(1).lower():
                    university = univ_label.group(1).strip()
                    continue
                if re.match(r"^affiliated\s+to\s+", seg, re.I):
                    university = re.sub(r"^affiliated\s+to\s+", "", seg, flags=re.I).strip()
                    continue

                if degree is None:
                    deg, fld = _split_degree_and_field(seg)
                    if deg is not None:
                        degree = deg
                        field_of_study = fld
                        continue

                if (
                    EXPECTED_YEAR_RE.fullmatch(seg)
                    or CGPA_RE.fullmatch(seg)
                    or DATE_RANGE_RE.fullmatch(seg)
                    or re.fullmatch(r"(?:expected\s+)?20[0-3]\d", seg, re.I)
                ):
                    continue

                if _looks_like_location(seg):
                    location = re.sub(r"^location\s*:\s*", "", seg, flags=re.I).strip()
                    continue

                if not institution:
                    clean_inst = DATE_RANGE_RE.sub("", seg)
                    clean_inst = EXPECTED_YEAR_RE.sub("", clean_inst).strip(" ,|-–—")
                    inst_name, trailing_loc = _split_trailing_location(clean_inst)
                    base_inst = inst_name or clean_inst
                    if (
                        university is None
                        and "," in base_inst
                        and "university" in base_inst.lower()
                        and re.search(
                            r"\b(?:college|institute|school|academy|polytechnic)\b",
                            base_inst,
                            re.I,
                        )
                    ):
                        comma_parts = [p.strip() for p in base_inst.split(",") if p.strip()]
                        if (
                            len(comma_parts) >= 2
                            and re.search(
                                r"\b(?:college|institute|school|academy|polytechnic)\b",
                                comma_parts[0],
                                re.I,
                            )
                            and "university" in comma_parts[1].lower()
                        ):
                            institution = comma_parts[0]
                            university = comma_parts[1]
                            if len(comma_parts) >= 3 and not location:
                                remainder_loc = ", ".join(comma_parts[2:])
                                if _looks_like_location(remainder_loc):
                                    location = remainder_loc
                        else:
                            institution = base_inst
                    else:
                        institution = base_inst
                    if trailing_loc and not location:
                        location = trailing_loc
                    continue

                if (
                    university is None
                    and "university" in seg.lower()
                    and not _DEGREE_LINE_RE.search(seg)
                ):
                    clean_univ, trailing_loc = _split_trailing_location(seg)
                    university = clean_univ
                    if trailing_loc and not location:
                        location = trailing_loc
                elif (
                    university is None
                    and "university" in institution.lower()
                    and re.search(r"\b(?:college|institute|school|academy)\b", seg, re.I)
                    and not _DEGREE_LINE_RE.search(seg)
                ):
                    university = institution
                    clean_inst, trailing_loc = _split_trailing_location(seg)
                    institution = clean_inst or seg
                    if trailing_loc and not location:
                        location = trailing_loc

            if not institution:
                institution = block[0]

            items.append(
                EducationItemSchema(
                    institution=institution,
                    university=university,
                    degree=degree,
                    field_of_study=field_of_study,
                    graduation_year=grad_year,
                    cgpa=cgpa,
                    location=location,
                    evidence_text=joined[:400],
                    source_section=sec.original_heading,
                )
            )
    return items


def _has_date_range(text: str) -> bool:
    return _extract_date_range(text)[2] is not None


def _is_date_only_line(text: str) -> bool:
    _, _, span = _extract_date_range(text)
    if not span:
        return False
    return not text.replace(span, "").strip(" ,|-–—()")


def _ends_with_prose_period(line: str) -> bool:
    stripped = line.strip()
    if not stripped.endswith("."):
        return False
    return not bool(
        re.search(
            r"\b(?:inc|incorporated|llc|llp|ltd|limited|corp|corporation|gmbh|"
            r"pvt\.?\s*ltd|plc|co|jr|sr|dr|mr|ms|prof)\.\s*$",
            stripped,
            re.I,
        )
    )


_EXP_PROSE_START_RE = re.compile(
    r"^(?:built|developed|engineered|implemented|designed|created|migrated|"
    r"automated|optimized|optimised|reduced|increased|improved|added|managed|"
    r"led|worked|completed|deployed|configured|tested|maintained|refactored|"
    r"analyzed|analysed|supported|architected|delivered|coordinated|operated)\b",
    re.I,
)


def _strip_date_span(line: str) -> tuple[str, bool]:
    _, _, span = _extract_date_range(line)
    if not span:
        return line.strip(), False
    return line.replace(span, "").strip(" ,|-–—()"), True


_EMPLOYMENT_META_TAG_RE = re.compile(
    r"\(?(?:full[\s-]+time|part[\s-]+time|contract|fte|internship)\)?",
    re.I,
)
_SENIORITY_LEVEL_SUFFIX_RE = re.compile(
    r"^(?:I|II|III|IV|V|VI|VII|VIII|IX|X|"
    r"junior|jr\.?|senior|sr\.?|lead|staff|principal|associate|"
    r"L[1-9]|level\s*[1-9]|tier\s*[1-9]|[1-6])$",
    re.I,
)


def _split_experience_header_segments(
    header_text: str,
) -> tuple[str | None, str | None, str | None, list[str]]:
    start_date: str | None = None
    end_date: str | None = None
    location: str | None = None
    non_meta_segments: list[str] = []
    for seg in [s.strip() for s in header_text.split("|") if s.strip()]:
        s_date, e_date, span = _extract_date_range(seg)
        if span:
            start_date = start_date or s_date
            end_date = end_date or e_date
            seg = seg.replace(span, "").strip(" ,|-–—()")
        if not seg or _EMPLOYMENT_META_TAG_RE.fullmatch(seg):
            continue
        if _looks_like_location(seg):
            location = re.sub(r"^location\s*:\s*", "", seg, flags=re.I).strip()
            continue
        non_meta_segments.append(seg)
    return start_date, end_date, location, non_meta_segments


def _has_complete_role_company_header(line: str) -> bool:
    """Return True when a header line already carries both role/company and a date range."""
    without_date, has_date = _strip_date_span(line)
    if not has_date or not without_date:
        return False
    _, _, _, non_meta_segments = _split_experience_header_segments(line)
    if "|" in line:
        if len(non_meta_segments) >= 2:
            return True
        if len(non_meta_segments) == 1:
            without_date = non_meta_segments[0]
        else:
            return False
    if re.search(r"\s+at\s+", without_date, re.I):
        return True
    if re.search(r"\s+[-–—]\s+", without_date):
        dash_parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", without_date) if p.strip()]
        if len(dash_parts) >= 2 and not _SENIORITY_LEVEL_SUFFIX_RE.fullmatch(dash_parts[-1]):
            return True
    if ", " in without_date:
        left, right = without_date.split(", ", 1)
        if _EXPERIENCE_ROLE_WORDS_RE.search(left.strip()) and not _looks_like_location(
            right.strip()
        ):
            return True
    return False


def _looks_like_explicit_experience_header_line(line: str) -> bool:
    """Return True only when line has structural evidence of a role/company header."""
    if not line or _ends_with_prose_period(line) or _is_date_only_line(line):
        return False
    without_date, has_date = _strip_date_span(line)
    if not without_date:
        return False
    if "|" in without_date:
        return len(without_date.split()) <= 12
    # Action-verb narrative prose must not become a header even if it contains role keywords.
    if _EXP_PROSE_START_RE.match(without_date) or (
        has_date
        and re.search(
            r"\b(?:from|during|since|until|through|between|across|while)\s*$",
            without_date,
            re.I,
        )
    ):
        return False
    if re.search(r"\s+[-–—]\s+", without_date):
        left = re.split(r"\s+[-–—]\s+", without_date, maxsplit=1)[0].strip()
        return len(left.split()) <= 6
    if re.search(r"\s+at\s+", without_date, re.I):
        left = re.split(r"\s+at\s+", without_date, maxsplit=1, flags=re.I)[0].strip()
        return len(without_date.split()) <= 8 and (
            has_date or bool(_EXPERIENCE_ROLE_WORDS_RE.search(left))
        )
    if (
        has_date
        and ", " in without_date
        and len(without_date.split()) <= 8
        and not _HEADER_PROSE_CLAUSE_RE.search(without_date)
    ):
        left = without_date.split(", ", 1)[0].strip()
        return bool(_EXPERIENCE_ROLE_WORDS_RE.search(left))
    return False


def _split_experience_blocks(content: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    raw_lines = content.splitlines()
    for idx, raw in enumerate(raw_lines):
        line = raw.strip()
        if not line:
            if current:
                blocks.append(current)
                current = []
            continue

        upcoming_non_blank: list[str] = []
        for upcoming in raw_lines[idx + 1 :]:
            u = upcoming.strip()
            if not u:
                break
            upcoming_non_blank.append(u)
            if len(upcoming_non_blank) >= 2:
                break
        next_in_block = upcoming_non_blank[0] if upcoming_non_blank else ""
        second_in_block = upcoming_non_blank[1] if len(upcoming_non_blank) > 1 else ""

        if current and _is_date_only_line(line):
            current.append(line)
            continue

        has_bullets = any(_is_bullet_line(item) for item in current)
        has_dates = any(_has_date_range(item) for item in current)
        has_prose_body = any(
            (_ends_with_prose_period(item) or len(item.split()) > 8)
            and not _is_date_only_line(item)
            for item in current[1:]
        )
        line_is_explicit_header = _looks_like_explicit_experience_header_line(line)
        single_line_dated_header = bool(
            len(current) == 1
            and has_dates
            and line_is_explicit_header
        )
        has_entry_body = (
            has_bullets
            or has_prose_body
            or (has_dates and len(current) >= 2)
            or single_line_dated_header
        )

        bullet_is_header = bool(
            _is_bullet_line(line) and current and "|" in line and _has_date_range(line)
        )
        two_line_header = bool(
            next_in_block
            and not _is_bullet_line(next_in_block)
            and not _ends_with_prose_period(line)
            and not _EXP_PROSE_START_RE.match(line)
            and not _HEADER_PROSE_CLAUSE_RE.search(line)
            and not _LOCATION_PROSE_PREFIX_RE.match(line)
            and len(line.split()) <= 8
            and (
                (
                    "|" in next_in_block
                    and not _ends_with_prose_period(next_in_block)
                    and not _EXP_PROSE_START_RE.match(next_in_block)
                )
                or (
                    bool(re.search(r"\s+[-–—]\s+", next_in_block))
                    and not _ends_with_prose_period(next_in_block)
                    and not _EXP_PROSE_START_RE.match(next_in_block)
                )
                or (
                    _has_date_range(next_in_block)
                    and not _ends_with_prose_period(next_in_block)
                    and not _EXP_PROSE_START_RE.match(next_in_block)
                    and len(next_in_block.split()) <= 8
                )
                or (
                    bool(second_in_block)
                    and _has_date_range(second_in_block)
                    and not _ends_with_prose_period(second_in_block)
                    and not _EXP_PROSE_START_RE.match(second_in_block)
                    and len(second_in_block.split()) <= 8
                    and not _ends_with_prose_period(next_in_block)
                    and not _EXP_PROSE_START_RE.match(next_in_block)
                    and len(next_in_block.split()) <= 8
                )
            )
        )
        short_role_header = bool(
            not _ends_with_prose_period(line)
            and not _EXP_PROSE_START_RE.match(line)
            and not _HEADER_PROSE_CLAUSE_RE.search(line)
            and not _LOCATION_PROSE_PREFIX_RE.match(line)
            and len(line.split()) <= 8
            and _EXPERIENCE_ROLE_WORDS_RE.search(line)
            and (
                two_line_header
                or (
                    bool(next_in_block)
                    and not _is_bullet_line(next_in_block)
                    and not _ends_with_prose_period(next_in_block)
                    and len(next_in_block.split()) <= 8
                )
            )
        )
        is_new_header = bullet_is_header or (
            not _is_bullet_line(line)
            and current
            and has_entry_body
            and (
                line_is_explicit_header
                or two_line_header
                or short_role_header
            )
        )
        if is_new_header:
            blocks.append(current)
            current = [line]
        else:
            current.append(line)
    if current:
        blocks.append(current)
    return blocks


def _extract_experience(
    sections: list[ResumeSection], *, force_internship: bool
) -> list[ExperienceItemSchema]:
    items: list[ExperienceItemSchema] = []
    for sec in sections:
        for block in _split_experience_blocks(sec.content):
            header_lines: list[str] = []
            bullets: list[str] = []
            description_lines: list[str] = []

            for line_idx, line in enumerate(block):
                if line_idx == 0 and _is_bullet_line(line):
                    header_lines.append(_strip_bullet(line))
                elif _is_bullet_line(line):
                    bullets.append(_strip_bullet(line))
                elif not header_lines or (
                    not bullets
                    and len(header_lines) == 1
                    and not _EXP_PROSE_START_RE.match(line)
                    and (
                        _is_date_only_line(line)
                        or "|" in line
                        or _looks_like_location(line)
                        or (
                            not _has_complete_role_company_header(header_lines[0])
                            and len(line.split()) <= 8
                            and not _HEADER_PROSE_CLAUSE_RE.search(line)
                        )
                    )
                    and not _ends_with_prose_period(line)
                ) or (
                    not bullets
                    and 2 <= len(header_lines) <= 3
                    and not _EXP_PROSE_START_RE.match(line)
                    and (
                        _is_date_only_line(line)
                        or "|" in line
                        or _looks_like_location(line)
                    )
                    and not _ends_with_prose_period(line)
                ):
                    header_lines.append(line)
                else:
                    description_lines.append(line)

            header_text = " | ".join(header_lines)
            lowered_header = header_text.lower()

            explicit_full_time = bool(
                re.search(r"\b(?:full[\s-]+time|fte)\b", lowered_header)
            )
            explicit_intern = bool(
                re.search(r"\b(?:intern(?:ship)?|industrial\s+training|trainee)\b", lowered_header)
            )
            is_intern = (force_internship or explicit_intern) and not explicit_full_time

            employment_type: str | None = None
            if explicit_full_time:
                employment_type = "full_time"
            elif is_intern:
                employment_type = "internship"
            elif re.search(r"\bcontract\b", lowered_header):
                employment_type = "contract"
            elif re.search(r"\bpart[\s-]+time\b", lowered_header):
                employment_type = "part_time"
            elif not force_internship:
                employment_type = "full_time"

            start_date, end_date, location, non_meta_segments = _split_experience_header_segments(
                header_text
            )
            role: str | None = None
            company: str = ""

            primary = non_meta_segments[0] if non_meta_segments else block[0]
            if len(non_meta_segments) >= 2:
                role = non_meta_segments[0]
                company = non_meta_segments[1]
                if location is None and len(non_meta_segments) >= 3:
                    for extra_seg in non_meta_segments[2:]:
                        if _looks_like_single_city_segment(extra_seg):
                            location = extra_seg
                            break
            elif re.search(r"\s+[-–—]\s+", primary):
                dash_parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", primary) if p.strip()]
                if len(dash_parts) >= 2 and not _SENIORITY_LEVEL_SUFFIX_RE.fullmatch(
                    dash_parts[-1]
                ):
                    company = dash_parts[-1]
                    role = " - ".join(dash_parts[:-1]).strip()
                else:
                    company = primary
            elif re.search(r"\s+at\s+", primary, re.I):
                left, right = re.split(r"\s+at\s+", primary, maxsplit=1, flags=re.I)
                role, company = left.strip(), right.strip()
            elif ", " in primary:
                left, right = primary.split(", ", 1)
                left_clean = left.strip()
                right_clean = right.strip()
                if (
                    left_clean
                    and right_clean
                    and _EXPERIENCE_ROLE_WORDS_RE.search(left_clean)
                    and not _COMPANY_SUFFIX_RE.fullmatch(right_clean)
                    and not _looks_like_location(right_clean)
                ):
                    role, company = left_clean, right_clean
                else:
                    company = primary
            else:
                company = primary

            company_clean, trailing_loc = _split_trailing_location(company)
            company = company_clean or company
            if trailing_loc and not location:
                location = trailing_loc

            if role:
                role = re.sub(
                    r"\s*\((?:full[\s-]+time|part[\s-]+time|contract|fte)\)\s*",
                    "",
                    role,
                    flags=re.I,
                ).strip()

            description = " ".join(description_lines).strip() or None
            items.append(
                ExperienceItemSchema(
                    company=company,
                    role=role,
                    start_date=start_date,
                    end_date=end_date,
                    location=location,
                    is_internship=is_intern,
                    employment_type=employment_type,
                    description=description,
                    bullets=bullets,
                    evidence_text="\n".join(block)[:500],
                    source_section=sec.original_heading,
                )
            )
    return items


def _extract_projects(sections: list[ResumeSection]) -> list[ProjectItemSchema]:
    items: list[ProjectItemSchema] = []
    all_tech = KNOWN_LANGUAGES + KNOWN_FRAMEWORKS + KNOWN_DATABASES + KNOWN_AI_ML
    tech_label_re = re.compile(
        r"^(?:tech(?:nologies)?(?:\s+stack|\s+used)?|stack|tools?|built\s+with)\s*:\s*(.+)$",
        re.I,
    )
    desc_label_re = re.compile(r"^(?:focus|description|overview|summary)\s*:\s*(.+)$", re.I)
    link_label_re = re.compile(
        r"^(?:links?|urls?|github|repo(?:sitory)?|demo|live(?:\s+demo)?)\s*:\s*(.+)$",
        re.I,
    )
    date_label_re = re.compile(r"^(?:dates?|duration|timeline)\s*:\s*(.+)$", re.I)

    for sec in sections:
        for block in split_project_blocks(sec.content):
            joined = "\n".join(block)
            title = extract_project_title(block[0])
            link_match = URL_RE.search(joined)
            link = link_match.group(0).rstrip(".,);]") if link_match else None

            dates: str | None = None
            start_date, end_date, span = _extract_date_range(block[0])
            if span:
                dates = f"{start_date} - {end_date}" if end_date else start_date
            elif paren_year := re.search(
                r"\(((?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+)?"
                r"20[0-3]\d|(?:spring|summer|fall|autumn|winter)\s+20[0-3]\d)\)",
                block[0],
                re.I,
            ):
                dates = paren_year.group(1).strip()

            explicit_tech: list[str] = []
            if "|" in block[0]:
                for seg in [s.strip() for s in block[0].split("|")[1:] if s.strip()]:
                    if URL_RE.search(seg):
                        continue
                    _, _, seg_span = _extract_date_range(seg)
                    if seg_span and seg == seg_span:
                        continue
                    if seg_span:
                        dates = dates or seg_span
                        seg = seg.replace(seg_span, "").strip(" ,-")
                    if seg:
                        explicit_tech.extend(
                            part.strip() for part in re.split(r"[,/;]", seg) if part.strip()
                        )

            description_parts: list[str] = []
            bullets: list[str] = []

            for raw_line in block[1:]:
                clean_line = (
                    _strip_bullet(raw_line) if _is_bullet_line(raw_line) else raw_line.strip()
                )
                if not clean_line:
                    continue

                if tech_match := tech_label_re.match(clean_line):
                    explicit_tech.extend(
                        part.strip()
                        for part in re.split(r"[,|/;•]", tech_match.group(1))
                        if part.strip()
                    )
                    continue
                if desc_match := desc_label_re.match(clean_line):
                    description_parts.append(desc_match.group(1).strip())
                    continue
                if link_label_match := link_label_re.match(clean_line):
                    url_in_label = URL_RE.search(link_label_match.group(1))
                    if url_in_label and link is None:
                        link = url_in_label.group(0).rstrip(".,);]")
                    continue
                if date_label_match := date_label_re.match(clean_line):
                    dates = dates or date_label_match.group(1).strip()
                    continue
                if URL_RE.fullmatch(clean_line):
                    continue
                if _is_bullet_line(raw_line):
                    bullets.append(clean_line)
                    continue

                _, _, line_span = _extract_date_range(clean_line)
                if line_span and clean_line == line_span:
                    dates = dates or line_span
                    continue
                description_parts.append(clean_line)

            keyword_tech = _match_keywords(joined, all_tech)
            technologies = _dedupe_preserve_order([*explicit_tech, *keyword_tech])
            description = " ".join(description_parts).strip() or None

            items.append(
                ProjectItemSchema(
                    name=title,
                    description=description,
                    technologies=technologies,
                    link=link,
                    dates=dates,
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
            clean = _strip_bullet(line)
            if not clean:
                continue
            clean = re.sub(
                r"^(?:certifications?(?:\s*(?:&|and)\s*awards?)?|certificates?|awards?)\s*:\s*",
                "",
                clean,
                flags=re.I,
            ).strip()
            for entry_text in split_multi_entry_line(clean):
                year: str | None = None
                issuer: str | None = None
                name = entry_text

                # Extract trailing or parenthesized year cleanly.
                paren_year = re.search(r"\(([^)]*?\b(20[0-3]\d|19[89]\d)\b[^)]*)\)\s*$", name)
                if paren_year:
                    year = paren_year.group(2)
                    inner = paren_year.group(1).replace(year, "").strip(" ,|-–—")
                    base_name = name[: paren_year.start()].strip(" ,|-–—")
                    if inner and _CERT_EXAM_CODE_RE.fullmatch(inner):
                        name = f"{base_name} ({inner})"
                    else:
                        if inner and not inner.lower().startswith("expected"):
                            issuer = inner
                        name = base_name
                else:
                    year_match = re.search(r"(?:[|;,\-–—]\s*|\s+)(20[0-3]\d|19[89]\d)\s*$", name)
                    if year_match:
                        year = year_match.group(1)
                        name = name[: year_match.start()].strip(" ,|;-–—")

                if "|" in name or ";" in name:
                    delim = "|" if "|" in name else ";"
                    parts = [p.strip() for p in name.split(delim) if p.strip()]
                    if len(parts) >= 2:
                        name = parts[0]
                        issuer = issuer or parts[1]
                elif by_match := re.match(r"^(.+?)\s+(?:issued\s+)?by\s+(.+)$", name, re.I):
                    name = by_match.group(1).strip(" ,|-–—")
                    issuer = issuer or by_match.group(2).strip(" ,|-–—")
                elif dash_match := re.match(r"^(.+?)\s+[-–—]\s+(.+)$", name):
                    left_side = dash_match.group(1).strip()
                    right = dash_match.group(2).strip()
                    right_tier_check = re.sub(r"\s*\([^)]*\)\s*$", "", right).strip().lower()
                    is_tier_or_score = bool(
                        right_tier_check in _CERT_TIER_WORDS
                        or any(right_tier_check.endswith(tier) for tier in _CERT_TIER_WORDS)
                        or re.search(r"\b\d{1,3}%\b", right)
                    )
                    is_vendor_track = bool(
                        _KNOWN_VENDOR_PREFIX_RE.match(left_side)
                        and not _EXPLICIT_CERT_ISSUER_RE.search(right)
                    )
                    if not is_tier_or_score and not is_vendor_track:
                        name = left_side
                        issuer = issuer or right
                elif paren_issuer := re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", name):
                    candidate_issuer = paren_issuer.group(2).strip()
                    if (
                        candidate_issuer.lower() not in _CERT_TIER_WORDS
                        and not _CERT_EXAM_CODE_RE.fullmatch(candidate_issuer)
                        and not re.search(r"\b\d{1,3}%\b", candidate_issuer)
                    ):
                        name = paren_issuer.group(1).strip()
                        issuer = issuer or candidate_issuer

                items.append(
                    CertificationItemSchema(
                        name=name,
                        issuer=issuer,
                        year=year,
                        evidence_text=entry_text,
                        source_section=sec.original_heading,
                    )
                )
    return items


def _extract_achievements(sections: list[ResumeSection]) -> list[AchievementItemSchema]:
    items: list[AchievementItemSchema] = []
    nested_glyph_re = re.compile(r"^\s*[◦○▪▫]\s+")
    for sec in sections:
        entries: list[list[str]] = []
        current: list[str] = []
        for raw in sec.content.splitlines():
            line = raw.strip()
            if not line:
                if current:
                    entries.append(current)
                    current = []
                continue
            indent = len(raw) - len(raw.lstrip())
            is_sub = bool(nested_glyph_re.match(line)) or (indent >= 2 and _is_bullet_line(line))
            if is_sub and current:
                current.append(line)
            elif _is_bullet_line(line):
                bullet_marker = line[0]
                child_marker = (
                    current[1][0] if len(current) > 1 and _is_bullet_line(current[1]) else None
                )
                looks_like_award_title = bool(
                    re.match(
                        r"^(?:winner|finalist|semi[\s-]?finalist|runner[\s-]+up|recipient|"
                        r"champion|1st|2nd|3rd|first|second|third|gold|silver|bronze|"
                        r"awarded|dean'?s?\s+list|best\s+(?:paper|project|performer)|"
                        r"patent|published)\b",
                        _strip_bullet(line),
                        re.I,
                    )
                )
                if (
                    current
                    and not _is_bullet_line(current[0])
                    and not looks_like_award_title
                    and (child_marker is None or bullet_marker == child_marker)
                ):
                    current.append(line)
                else:
                    if current:
                        entries.append(current)
                    current = [line]
            else:
                if current:
                    entries.append(current)
                current = [line]
        if current:
            entries.append(current)

        for entry in entries:
            clean_header = _strip_bullet(entry[0])
            if not clean_header:
                continue
            if re.match(r"^(?:tech\s+stack|technologies|tools)\s*:", clean_header, re.I):
                continue
            # Avoid classifying pure employment lines with dates as achievements without evidence.
            if DATE_RANGE_RE.search(clean_header) and re.search(
                r"\b(?:intern|engineer|developer|analyst|manager)\b", clean_header, re.I
            ) and not re.search(
                r"\b(?:winner|award|prize|hackathon|finalist|scholarship|rank|honor|publication)\b",
                clean_header,
                re.I,
            ):
                continue

            title = clean_header
            description_parts: list[str] = []
            if ": " in clean_header:
                left, right = clean_header.split(": ", 1)
                if len(left.split()) <= 10:
                    title = left.strip()
                    if right.strip():
                        description_parts.append(right.strip())
            elif re.search(r"\s+[—–]\s+", clean_header):
                left, right = re.split(r"\s+[—–]\s+", clean_header, maxsplit=1)
                title = left.strip()
                if right.strip():
                    description_parts.append(right.strip())

            for sub_line in entry[1:]:
                sub_clean = _strip_bullet(sub_line)
                if sub_clean:
                    description_parts.append(sub_clean)

            description = "; ".join(description_parts).strip() or None
            items.append(
                AchievementItemSchema(
                    title=title,
                    description=description,
                    evidence_text="\n".join(entry)[:500],
                    source_section=sec.original_heading,
                )
            )
    return items


def _extract_leadership(sections: list[ResumeSection]) -> list[LeadershipItemSchema]:
    items: list[LeadershipItemSchema] = []
    for sec in sections:
        entries: list[list[str]] = []
        current: list[str] = []
        for raw in sec.content.splitlines():
            line = raw.strip()
            if not line:
                if current:
                    entries.append(current)
                    current = []
                continue
            if _is_bullet_line(line):
                if current and not _is_bullet_line(current[0]):
                    current.append(line)
                else:
                    if current:
                        entries.append(current)
                    current = [line]
            else:
                if current:
                    entries.append(current)
                current = [line]
        if current:
            entries.append(current)

        for entry in entries:
            header = _strip_bullet(entry[0])
            bullets = [_strip_bullet(item) for item in entry[1:] if _is_bullet_line(item)]
            extra_desc = [item for item in entry[1:] if not _is_bullet_line(item)]
            dates: str | None = None
            start_d, end_d, span = _extract_date_range(header)
            if span:
                dates = f"{start_d} - {end_d}" if end_d else start_d
                header = header.replace(span, "").strip(" ,|-–—()")

            description = " ".join(extra_desc).strip() or None
            if ": " in header:
                left, right = header.split(": ", 1)
                header = left.strip()
                description = (
                    f"{right.strip()} {description}".strip() if description else right.strip()
                )

            role = header
            organization: str | None = None
            if "|" in header:
                parts = [p.strip() for p in header.split("|") if p.strip()]
                role = parts[0]
                organization = parts[1] if len(parts) > 1 else None
            elif re.search(r"\s+[-–—]\s+", header):
                left, right = re.split(r"\s+[-–—]\s+", header, maxsplit=1)
                role, organization = left.strip(), right.strip()
            elif ", " in header:
                left, right = header.split(", ", 1)
                role, organization = left.strip(), right.strip()

            items.append(
                LeadershipItemSchema(
                    role=role,
                    organization=organization,
                    dates=dates,
                    description=description,
                    bullets=bullets,
                    evidence_text="\n".join(entry)[:500],
                    source_section=sec.original_heading,
                )
            )
    return items
