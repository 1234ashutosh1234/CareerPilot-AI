# CareerPilot AI — System Architecture

## 1. Architectural Overview

**CareerPilot AI** uses a modular, async-first service architecture with a **React + TypeScript** single-page application, a **FastAPI** backend API, a **LangGraph** stateful orchestration layer, **PostgreSQL + pgvector** as the unified relational, checkpoint, and vector store, and **Redis** for asynchronous background task execution, scheduling, and rate-limiting.

### Design Principles
- **Unified Persistence (`PostgreSQL + pgvector`)**: Transactional records, LangGraph workflow checkpoints, and candidate/job embeddings live in one ACID-compliant database, eliminating cross-database synchronization bugs.
- **Background Offloading (`Redis` + Async Workers)**: Heavy operations (PDF parsing, embedding generation, batch job ingestion, multi-step LangGraph execution) run asynchronously via Redis workers while the API remains responsive.
- **Human-in-the-Loop (HITL) by Design**: LangGraph checkpoints pause workflows before finalizing outreach or application submission packets, surfacing drafts in the React UI for explicit user approval.

---

## 2. System Architecture Diagram

```mermaid
flowchart TB
    User["Job Seeker / User"]

    subgraph Client["Presentation Layer"]
        FE["React Frontend (Vite + TypeScript + TanStack Query)"]
    end

    subgraph APILayer["API & Security Gateway"]
        API["FastAPI Backend (REST + SSE/WebSocket)"]
        AUTH["Authentication (JWT Access/Refresh + Argon2 + RBAC)"]
    end

    subgraph CoreServices["Domain & Ingestion Services"]
        RP["Resume Parser (PDF/DOCX Extraction + Schema Normalization)"]
        CP["Candidate Profile (Skills, Experience, Preferences, Evidence)"]
        JDC["Job Discovery Connectors (Greenhouse, Lever, Ashby, RSS, URL Import)"]
    end

    subgraph AILayer["AI Orchestration & Retrieval Layer"]
        LG["LangGraph Orchestration (Stateful Workflows + HITL Checkpoints)"]
        RAG["RAG Retrieval (Hybrid pgvector Semantic + Lexical Search)"]
        JM["Job Matching (Constraint Filters + Similarity + Gap Scorecard)"]
        RO["Resume Optimization (Grounded Tailoring + ATS Diff + Export)"]
        HRO["HR Outreach (Personalized Recruiter Drafts + Approval Queue)"]
        AA["Application Assistant (Screening Q&A + Autofill Packet + Tracker)"]
    end

    subgraph InfraLayer["Persistence & Async Infrastructure"]
        PG[("PostgreSQL and pgvector (Relational State, Embeddings, Checkpoints)")]
        REDIS[("Redis / Background Tasks (ARQ Worker Queue, Scheduler, Cache, Rate Limits)")]
    end

    ExtSources["External Job Boards & ATS APIs"]
    LLM["LLM & Embedding Providers (OpenAI / Gemini / Anthropic / Local)"]

    User --> FE
    FE -->|"HTTPS / JSON / SSE"| API
    API --> AUTH
    AUTH --> PG
    AUTH --> REDIS

    API --> RP
    API --> CP
    API --> LG
    API --> REDIS

    RP -->|"Structured Facts & Chunks"| CP
    RP -->|"Generate Embeddings"| RAG
    CP --> PG

    REDIS -->|"Scheduled / Queued Ingestion"| JDC
    JDC -->|"Fetch Normalized Jobs"| ExtSources
    JDC -->|"Store Jobs & Trigger Indexing"| PG
    JDC -->|"Enqueue Embedding & Match Jobs"| REDIS

    REDIS -->|"Execute Async Graph Runs"| LG
    LG --> JM
    LG --> RO
    LG --> HRO
    LG --> AA
    LG -->|"Persist Graph State & Interrupts"| PG

    JM --> RAG
    RO --> RAG
    HRO --> RAG
    AA --> RAG

    RAG <-->|"Vector & SQL Queries"| PG
    RAG -->|"Embeddings"| LLM

    RP -->|"Structured Extraction"| LLM
    JM -->|"Scoring & Gap Analysis"| LLM
    RO -->|"Grounded Bullet Rewriting"| LLM
    HRO -->|"Draft Generation"| LLM
    AA -->|"Q&A Drafting"| LLM

    RO -->|"Tailored Artifacts & Diffs"| API
    HRO -->|"Approval Queue Drafts"| API
    AA -->|"Pipeline Status & Packets"| API
```

---

## 3. Component Responsibilities

| Component | Responsibility |
| :--- | :--- |
| **React Frontend** | Interactive SPA for resume upload, profile editing, job match exploration, side-by-side resume diff review, HITL outreach approval queue, and application Kanban tracker. |
| **FastAPI Backend** | Versioned REST API (`/api/v1`), OpenAPI schema generation, dependency injection, SSE progress streaming for long-running workflows, and request validation via Pydantic v2. |
| **Authentication** | User signup/login, Argon2 password hashing, short-lived JWT access tokens, rotating refresh tokens stored/revoked in Redis/PostgreSQL, and strict `user_id` ownership enforcement. |
| **Resume Parser** | Extracts clean text/layout from PDF (`PyMuPDF`) and DOCX (`python-docx`), splits into atomic career evidence chunks, and runs schema-enforced LLM extraction into structured JSON. |
| **Candidate Profile** | Canonical representation of the user's verified work history, bullet evidence, projects, skills, education, and hard search constraints (location, remote, visa, salary). |
| **Job Discovery Connectors** | Pluggable `JobConnector` adapters for public ATS JSON feeds (Greenhouse, Lever, Ashby), RSS feeds, and manual job URL/text ingestion with URL/content-hash deduplication. |
| **RAG Retrieval** | Hybrid retrieval combining `pgvector` HNSW cosine similarity with PostgreSQL full-text search (`tsvector`/BM25-style ranking), always scoped by `user_id` for candidate evidence. |
| **LangGraph Orchestration** | Stateful directed graphs with `PostgresSaver` checkpointing for multi-step pipelines (`match_pipeline`, `tailor_resume_pipeline`, `outreach_application_pipeline`) and HITL `interrupt()` gates. |
| **Job Matching** | Evaluates candidate-job compatibility using hard-constraint filters + hybrid semantic overlap, outputting a 0–100 score, matched skills, missing gaps, and evidence citations. |
| **Resume Optimization** | Tailors bullet phrasing and section ordering to a target job description using strictly retrieved candidate evidence; produces ATS coverage metrics, structured diffs, and PDF/DOCX exports. |
| **HR Outreach** | Identifies role context and drafts tailored recruiter/hiring-manager outreach messages; enforces `PENDING_APPROVAL` status until explicitly approved by the user. |
| **Application Assistant** | Drafts grounded answers to employer screening questions using candidate RAG, assembles application packets, and manages application lifecycle states (`Saved` → `Tailored` → `Applied` → `Interviewing` → `Offer`). |
| **PostgreSQL and pgvector** | Primary relational database (`users`, `candidate_profiles`, `jobs`, `matches`, `tailored_resumes`, `outreach_drafts`, `applications`), `pgvector` embeddings, and LangGraph checkpoint tables. |
| **Redis / Background Tasks** | Async worker queue (`ARQ`), cron/periodic job board polling, distributed locks to prevent duplicate ingestion, API rate-limiting counters, and ephemeral workflow status pub/sub. |

---

## 4. Core Data Flows

### Flow A: Resume Ingestion & Indexing
1. User uploads a PDF/DOCX in the **React Frontend** -> `POST /api/v1/resumes/upload`.
2. **FastAPI** validates MIME/magic bytes, stores the raw file, creates a `ResumeDocument` record (`status=PROCESSING`), and enqueues a Redis task.
3. **Redis Worker** runs **Resume Parser** -> extracts text -> calls LLM structured extraction -> updates **Candidate Profile** (`status=NEEDS_REVIEW`).
4. Worker chunks verified experience/project bullets into `CandidateEvidence` rows, generates embeddings, and upserts vectors into **PostgreSQL (`pgvector`)**.

### Flow B: Job Discovery & Hybrid Matching
1. **Redis Scheduler** triggers **Job Discovery Connectors** periodically (or on user request).
2. Connectors normalize external postings, deduplicate by `(source, external_id)` and content hash, embed job requirements, and persist to **PostgreSQL (`pgvector`)**.
3. **Job Matching** runs hard constraint filtering (location/remote/work-auth) + **RAG Retrieval** similarity scoring -> stores explainable `JobMatch` records.

### Flow C: LangGraph Resume Tailoring & HITL Outreach/Application
1. User clicks **Tailor & Prepare Application** for a matched job.
2. **FastAPI** starts a **LangGraph** run persisted in PostgreSQL (`thread_id`) via a Redis worker.
3. Graph nodes execute: `fetch_job_context` → `retrieve_candidate_evidence (RAG)` → `optimize_resume` → `verify_grounding_citations` → `draft_application_qa` → `draft_hr_outreach`.
4. Graph hits an `interrupt()` before marking outreach/application ready for external use.
5. User reviews the diff, Q&A answers, and outreach draft in **React**, edits if needed, and clicks **Approve** -> `POST /api/v1/workflows/{id}/resume` completes the graph and updates the tracker.

---

## 5. Proposed Repository & Folder Structure

```text
f:\CareerPilot-AI\
├── .github/
│   └── workflows/              # CI: ruff, mypy, pytest, tsc, eslint, vitest
├── docs/
│   └── adr/                    # Architecture Decision Records
├── infra/
│   ├── docker/
│   │   ├── backend.Dockerfile
│   │   ├── worker.Dockerfile
│   │   └── frontend.Dockerfile
│   └── postgres/
│       └── init.sql            # Enables pgvector extension
├── backend/
│   ├── .python-version         # Pinned to 3.12
│   ├── pyproject.toml          # uv dependencies, ruff, mypy, pytest config
│   ├── alembic.ini
│   ├── alembic/
│   │   └── versions/
│   ├── app/
│   │   ├── main.py             # FastAPI app factory & lifespan
│   │   ├── core/               # config, security, logging, exceptions
│   │   ├── db/                 # session, base models, pgvector helpers
│   │   ├── models/             # SQLAlchemy 2.0 ORM models
│   │   ├── schemas/            # Pydantic v2 request/response/LLM schemas
│   │   ├── repositories/       # User-scoped data access & hybrid RAG queries
│   │   ├── services/           # Business logic & grounding validators
│   │   ├── connectors/         # JobConnector protocol + Greenhouse/Lever/RSS
│   │   ├── agents/             # LangGraph state, nodes, checkpointer, graphs
│   │   ├── providers/          # LLMProvider & EmbeddingProvider abstractions
│   │   ├── workers/            # Redis ARQ worker definitions & cron schedules
│   │   └── api/
│   │       └── v1/             # Auth, profile, resumes, jobs, matches, workflows
│   └── tests/
│       ├── unit/
│       ├── integration/
│       └── evals/              # Grounding & matching quality evaluation suite
├── frontend/
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   ├── index.html
│   └── src/
│       ├── app/                # Router, QueryClient, AuthProvider
│       ├── components/ui/      # Reusable UI primitives
│       ├── lib/                # Typed API client, auth token helpers, utils
│       └── features/
│           ├── auth/
│           ├── profile/
│           ├── jobs/
│           ├── resume/
│           ├── outreach/
│           └── applications/
├── .env.example
├── .gitignore
├── docker-compose.yml          # Local Postgres+pgvector, Redis, Backend, Worker, Frontend
├── PROJECT_BRIEF.md
├── DEVELOPMENT_RULES.md
├── ARCHITECTURE.md
├── DEVELOPMENT_ROADMAP.md
└── README.md
```

---

## 6. Key Architectural Decisions & Tradeoffs

| Decision | Choice | Rationale |
| :--- | :--- | :--- |
| **Python Version** | **Python 3.12** managed via `uv` | Host has Python 3.14.5/3.13.17, which frequently lack prebuilt binary wheels for AI/ML/DB C-extensions on Windows. Pinning 3.12 via `uv` guarantees reproducible builds. |
| **Vector Store** | **`pgvector` inside PostgreSQL 16** | Avoids running a separate vector DB (Qdrant/Pinecone/Milvus), keeps relational filters (`user_id`, `location`, `status`) transactional with vector search, and hosts LangGraph checkpoints. |
| **Background Queue** | **ARQ** (async Redis queue) over Celery | FastAPI, SQLAlchemy async, httpx, and LangGraph are natively `asyncio`; ARQ avoids Celery's Windows process-pool caveats and shares async DB/LLM clients cleanly. |
| **Frontend Package Manager** | **`npm`** (v11.19.1) | Already installed alongside Node v24.11.0; `pnpm` is not currently installed on the machine. |
| **Outreach Delivery** | **Draft + Approval Queue first**, optional SMTP/API later | Prevents accidental spam/reputation damage and enforces strict HITL compliance before external communication. |

---

## 7. Potential Technical Risks & Mitigations

1. **Host Environment & Toolchain Mismatches (Observed)**:
   - *Risk*: System PATH resolves `python` to the blocked Windows Store alias (`WindowsApps\python.exe`), `psql` and `redis-server` are absent locally, `docker compose` plugin subcommand is missing (`docker-compose.exe` exists instead), and Docker Desktop daemon is currently stopped/unreachable.
   - *Mitigation*: Enforce `uv` with pinned Python 3.12 (`.python-version`), use `docker-compose.yml` compatible with `docker-compose.exe`, and start Docker Desktop before Phase 1 database work.
2. **LLM Hallucination in Resume Tailoring**:
   - *Risk*: LLMs may invent metrics, tools, or job titles to satisfy job keywords.
   - *Mitigation*: Two-stage generation + programmatic verification: every rewritten bullet must return `source_evidence_ids`, pass a grounding check against the candidate profile, and display a side-by-side diff highlighting changes.
3. **Prompt Injection via External Job Descriptions**:
   - *Risk*: Malicious text embedded inside scraped job postings could hijack downstream LLM prompts.
   - *Mitigation*: Sanitize HTML/markdown, strip hidden text, wrap untrusted job content in strict XML delimiters, and use structured-output schemas with zero tool-execution privileges inside parsing/matching prompts.
4. **Job Connector Breakage & Rate Limits**:
   - *Risk*: External ATS endpoints change payloads or throttle bulk polling.
   - *Mitigation*: Isolate each source behind a strict `JobConnector` contract with schema validation, exponential backoff, Redis rate-limit buckets, and dead-letter logging.
5. **PDF Parsing Degradation on Complex Layouts**:
   - *Risk*: Two-column or design-heavy resumes scramble reading order in naive text extractors.
   - *Mitigation*: Use `PyMuPDF` block/layout-aware extraction with fallback heuristics, plus an interactive **Profile Review UI** so the candidate verifies parsed fields before indexing into RAG.
6. **Long-Running Workflow Failures**:
   - *Risk*: LLM API timeouts mid-pipeline lose partial progress or duplicate side effects.
   - *Mitigation*: Persist every LangGraph node transition via `PostgresSaver`, enforce idempotency keys on Redis tasks, and expose SSE/polling status endpoints.
