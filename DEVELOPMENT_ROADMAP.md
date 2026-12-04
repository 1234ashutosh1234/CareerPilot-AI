# CareerPilot AI — Development Roadmap

This roadmap breaks **CareerPilot AI** into 7 structured phases (Phase 0 – Phase 6), with explicit dependencies, deliverables, and verification gates.

---

## Required Dependencies Overview

### Backend (`backend/pyproject.toml` via `uv`, Python 3.12)
- **Web & API**: `fastapi`, `uvicorn[standard]`, `pydantic>=2.0`, `pydantic-settings`, `python-multipart`
- **Database & Vector**: `sqlalchemy[asyncio]`, `psycopg[binary,pool]` (or `asyncpg`), `alembic`, `pgvector`
- **Auth & Security**: `pwdlib[argon2]`, `pyjwt`, `cryptography`
- **AI / Orchestration / RAG**: `langgraph`, `langgraph-checkpoint-postgres`, `langchain-core`, `openai` / `google-genai` / `anthropic` (behind provider interfaces), `tiktoken`
- **Document Parsing & Export**: `pymupdf`, `python-docx`, `weasyprint` or `reportlab` (PDF export), `beautifulsoup4`, `bleach`
- **Background Queue & HTTP**: `redis`, `arq`, `httpx`, `tenacity`
- **Observability & Dev/Test**: `structlog`, `pytest`, `pytest-asyncio`, `ruff`, `mypy`, `respx`

### Frontend (`frontend/package.json` via `npm`, Node v24)
- **Core**: `react`, `react-dom`, `react-router-dom`, `typescript`, `vite`
- **State & Forms**: `@tanstack/react-query`, `react-hook-form`, `zod`, `@hookform/resolvers`
- **UI & Visualization**: `tailwindcss`, `lucide-react`, `diff` (for side-by-side resume diffing)
- **Dev & Test**: `eslint`, `prettier`, `vitest`, `@testing-library/react`, `@playwright/test`

### Infrastructure (`docker-compose.yml`)
- `pgvector/pgvector:pg16` (PostgreSQL 16 + pgvector extension)
- `redis:7-alpine` (ARQ queue, rate-limit counters, pub/sub)

---

## Phase-by-Phase Implementation Plan

### Phase 0: Environment & Infrastructure Bootstrap
**Goal**: Turn the empty workspace into a reproducible, version-controlled engineering environment.
- **Tasks**:
  - Initialize Git repository (`git init`) with comprehensive `.gitignore` and `.env.example`.
  - Pin Python 3.12 (`backend/.python-version`) and initialize `uv` project (`backend/pyproject.toml`).
  - Create `docker-compose.yml` for `postgres` (`pgvector:pg16`), `redis` (`7-alpine`), and initialization SQL (`CREATE EXTENSION IF NOT EXISTS vector;`).
  - Verify Docker Desktop startup and `docker-compose` connectivity.
  - Scaffold `frontend/` with Vite + React + TypeScript strict mode (`npm create vite@latest`).
  - Configure `ruff`, `mypy`, `pytest`, `eslint`, and `prettier`.
- **Exit Gate**: `docker-compose up -d postgres redis` healthy, `uv run pytest` passes smoke test, `npm run build` and `tsc --noEmit` pass cleanly.

---

### Phase 1: Foundation — FastAPI Core, Authentication & React Shell
**Goal**: Establish database migrations, user authentication, tenant isolation, and authenticated UI navigation.
- **Tasks**:
  - Implement FastAPI app factory, structured logging (`structlog`), healthcheck (`/health/live`, `/health/ready` verifying Postgres + Redis), and CORS/security headers.
  - Configure async SQLAlchemy 2.0 + Alembic migrations.
  - Implement `User` model and JWT access/refresh token auth (`Argon2` password hashing, refresh token rotation/revocation in Redis).
  - Build React application shell (AppLayout, Auth routes, protected route guard, Axios/Fetch client with silent token refresh, TanStack Query provider).
- **Exit Gate**: Register, login, refresh, logout, and protected endpoint integration tests pass; React login/dashboard flow works end-to-end.

---

### Phase 2: Resume Parser & Canonical Candidate Profile
**Goal**: Ingest resumes, extract structured career facts, let users verify them, and index evidence vectors.
- **Tasks**:
  - Build secure file upload endpoint (`POST /api/v1/resumes/upload`) with MIME/magic-byte validation and 10 MB limit.
  - Set up Redis `ARQ` worker service for async document processing.
  - Implement `LLMProvider` and `EmbeddingProvider` abstractions.
  - Implement PDF (`PyMuPDF`) and DOCX (`python-docx`) text extraction + structured LLM profile extraction (`CandidateProfile`, `WorkExperience`, `Education`, `Skill`, `CandidateEvidence`).
  - Chunk experience/project bullets into `CandidateEvidence` records and store `pgvector` embeddings + `tsvector` index.
  - Build React **Profile & Resume Review UI** allowing edits and re-indexing.
- **Exit Gate**: Uploading sample PDF/DOCX resumes populates verified profile records and `pgvector` embeddings scoped by `user_id`; unit tests validate schema edge cases and upload security.

---

### Phase 3: Job Discovery Connectors & Hybrid Matching Engine
**Goal**: Ingest normalized job postings from legal sources and compute explainable candidate-job matches.
- **Tasks**:
  - Define `JobConnector` protocol and canonical `JobPosting` schema with deduplication (`source`, `external_id`, `content_hash`).
  - Implement initial connectors: Greenhouse public board JSON, Lever public JSON, RSS/Atom feed, and manual Job URL / Paste-JD importer (with HTML sanitization against prompt injection).
  - Implement scheduled Redis/ARQ ingestion jobs with per-domain rate limiting.
  - Build **RAG Retrieval** service (hybrid `pgvector` cosine similarity + Postgres full-text search) and **Job Matching** scorer (hard constraint filters + semantic/lexical overlap + structured gap scorecard).
  - Build React **Job Feed & Match Explorer** (score breakdown, matched vs missing requirements, citations to candidate evidence).
- **Exit Gate**: Connectors ingest and deduplicate jobs without duplicates; match engine produces deterministic constraint checks + explainable scorecards backed by unit & integration tests.

---

### Phase 4: LangGraph Orchestration & Grounded Resume Optimization
**Goal**: Orchestrate multi-step tailoring workflows with strict truthfulness verification and exportable artifacts.
- **Tasks**:
  - Configure LangGraph `PostgresSaver` checkpointer for durable state persistence.
  - Build `tailor_resume_pipeline` graph: `load_job_and_profile` → `retrieve_relevant_evidence` → `generate_tailored_sections` → `verify_grounding_invariants` → `compute_ats_coverage`.
  - Implement programmatic **Grounding Verifier** ensuring every tailored bullet references valid `source_evidence_ids` and flags unverified claims.
  - Add SSE/polling workflow status endpoints (`GET /api/v1/workflows/{id}`).
  - Build React **Resume Tailor Studio** (side-by-side diff view, ATS keyword coverage, grounding badges, DOCX/PDF export).
- **Exit Gate**: Tailoring graph completes with persisted checkpoints, rejects/flags ungrounded claims in automated tests, and exports clean PDF/DOCX resumes.

---

### Phase 5: HR Outreach & Application Assistant (HITL Approval Queue)
**Goal**: Streamline recruiter outreach and application responses with mandatory human approval gates.
- **Tasks**:
  - Build `outreach_application_pipeline` LangGraph workflow with `interrupt()` before finalizing outreach or application submission packets.
  - Implement **HR Outreach** drafting service (tailored email & concise LinkedIn note variants grounded in match highlights) with `PENDING_APPROVAL` → `APPROVED` → `SENT` / `COPIED` state transitions.
  - Implement **Application Assistant**: RAG-grounded screening question answering (`Question` + `DraftAnswer` + `source_evidence_ids`) and application pipeline tracker (`Saved`, `Tailored`, `Applied`, `Outreach Sent`, `Interviewing`, `Offer`, `Archived`).
  - Build React **Approval Queue**, **Application Assistant Drawer**, and **Kanban / Table Tracker**.
- **Exit Gate**: Interrupted LangGraph workflows pause cleanly in PostgreSQL, resume upon user approval in React, and zero outreach messages can be marked ready/sent without explicit user confirmation.

---

### Phase 6: Hardening, Observability, Evals & Production Readiness
**Goal**: Validate AI quality, security posture, and operational reliability before production launch.
- **Tasks**:
  - Build automated LLM evaluation suite (`tests/evals/`) testing resume grounding faithfulness, prompt-injection resistance, and match ranking quality.
  - Add per-user LLM token/cost telemetry, API rate limiting via Redis, and Prometheus/OpenTelemetry-compatible metrics hooks.
  - Add Playwright E2E tests covering core user journeys (Signup → Upload Resume → Match Job → Tailor Resume → Approve Outreach → Track Application).
  - Finalize production Dockerfiles (`backend`, `worker`, `frontend`), CI workflow (`.github/workflows/ci.yml`), and deployment runbook.
- **Exit Gate**: Full CI suite (`ruff`, `mypy`, `pytest`, `evals`, `tsc`, `eslint`, `vitest`, `playwright`) passes; security checklist verified.
