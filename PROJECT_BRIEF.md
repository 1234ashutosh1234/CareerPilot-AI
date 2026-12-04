# CareerPilot AI — Project Brief

## 1. Executive Summary

**CareerPilot AI** is an AI-assisted career copilot and job-application workspace that helps job seekers discover relevant roles, understand skill fit transparently, tailor resumes strictly from verified career history, draft personalized HR/recruiter outreach, and manage applications through human-in-the-loop (HITL) workflows.

Unlike opaque "auto-apply spam bots," CareerPilot AI treats **factual accuracy**, **explainability**, and **user approval** as first-class system invariants.

---

## 2. Problem Statement

Job seekers face four compounding bottlenecks:
1. **Fragmented Job Discovery**: Relevant roles are scattered across ATS boards (Greenhouse, Lever, Ashby), company career pages, and job feeds with inconsistent formatting and noisy keyword search.
2. **Opaque Resume Screening**: Candidates struggle to identify which real experiences best match a role's requirements without fabricating or keyword-stuffing.
3. **Repetitive Application Friction**: Answering recurring role-specific questions and tracking application stages across dozens of portals is error-prone.
4. **Generic Outreach**: Cold messages to recruiters fail when they lack grounded alignment between the candidate's actual achievements and the target team's needs.

---

## 3. Target Users

- **Primary Users**: Software engineers, data/AI practitioners, product builders, and technical professionals actively searching for roles or selectively exploring opportunities.
- **Secondary Users (Future)**: Career coaches or university placement mentors reviewing candidate readiness and tailored artifacts.

---

## 4. Core Product Scope (MVP → Full Platform)

### 4.1 Authentication & Candidate Workspace
- Secure user registration, login, JWT access/refresh token rotation, and workspace isolation.
- Encrypted storage for user-configured provider keys or optional integrations.

### 4.2 Resume Parser & Canonical Candidate Profile
- Upload existing resumes (PDF, DOCX, Markdown/Text).
- Parse unstructured documents into a **Canonical Candidate Profile** (contact info, summary, work history with bullet-level evidence, projects, education, certifications, skills, work authorization, location/compensation preferences).
- Store atomic **career evidence chunks** with vector embeddings in `pgvector` for downstream RAG grounding.

### 4.3 Job Discovery Connectors
- Pluggable connector architecture for legal, API/feed-based job ingestion (e.g., public ATS JSON endpoints such as Greenhouse/Lever/Ashby boards, RSS/Atom feeds, and manual job URL/text import).
- Deduplication, normalization into a canonical `JobPosting` schema, and scheduled background refresh via Redis workers.

### 4.4 Hybrid RAG Retrieval & Job Matching
- Combine structured hard-filter checks (location, remote policy, visa/work authorization, seniority, compensation band) with semantic vector similarity (`pgvector`) and lexical keyword overlap.
- Produce an **explainable match scorecard**: matched requirements, missing/weak requirements, and supporting candidate evidence citations.

### 4.5 LangGraph Orchestration
- Stateful multi-step workflow engine coordinating long-running career pipelines:
  - `Discovery & Match Graph`
  - `Resume Tailoring Graph`
  - `Outreach & Application Graph`
- Persistent PostgreSQL checkpointing supporting pause/resume and explicit **human-in-the-loop (HITL)** approval gates before any external action or export.

### 4.6 Grounded Resume Optimization
- Re-rank, reframe, and emphasize verified candidate bullets to align with a target job description.
- **Strict Grounding Rule**: Never invent employers, titles, dates, metrics, or unverified skills.
- Side-by-side diff view, ATS keyword coverage report, and clean PDF/DOCX export.

### 4.7 HR Outreach & Application Assistant
- **HR Outreach**: Draft personalized recruiter/hiring-manager outreach messages (email / LinkedIn note templates) grounded in role requirements and candidate achievements; held in an approval queue for manual review/send (or user-authorized SMTP/API dispatch).
- **Application Assistant**: Generate grounded answers to application screening questions via RAG over the candidate profile, prepare autofill packets, and track pipeline stages (`Saved` → `Tailored` → `Applied` → `Outreach Sent` → `Interviewing` → `Offer` / `Archived`).

---

## 5. Explicit Non-Goals & Guardrails

1. **No Resume Fabrication**: The system must never hallucinate credentials, degrees, companies, dates, or fake metrics.
2. **No Unapproved Auto-Apply / Spam**: CareerPilot AI will never submit job applications or send emails/messages to recruiters without explicit human review and approval.
3. **No Anti-Bot / CAPTCHA Circumvention**: Connectors must only use official APIs, public feeds, or user-provided job descriptions—never bypass CAPTCHAs, login walls, or platform Terms of Service.
4. **No Shared Tenant Data Leakage**: Candidate profiles, resumes, embeddings, and drafts are strictly isolated per user (`user_id` scoping on every query and vector lookup).

---

## 6. Success Criteria

| Dimension | Target |
| :--- | :--- |
| **Grounding Integrity** | 100% of tailored resume bullets trace back to verified candidate profile items or user-approved edits. |
| **Parsing Accuracy** | Clean structured extraction of sections, dates, roles, and skills across standard single/multi-column PDF & DOCX resumes. |
| **Match Explainability** | Every job match score includes concrete matched skills, gap analysis, and evidence references. |
| **Workflow Reliability** | Background ingestion and LangGraph runs survive worker restarts via Postgres checkpoints and Redis retries. |
| **Developer Velocity** | Reproducible local stack (`docker-compose`, `uv`, `npm`) with automated lint, typecheck, and test suites. |
