# CareerPilot AI

An AI-powered career copilot and job-application workspace built with **React**, **FastAPI**, **LangGraph**, **PostgreSQL + pgvector**, and **Redis**.

> **Current Status**: Planning & Architecture Blueprint complete (Pre-Phase 1). No application code has been written yet.

---

## Key Capabilities

- **Resume Parser & Canonical Profile**: Extracts structured work history, projects, skills, and bullet-level career evidence from PDF/DOCX resumes into a user-verified profile.
- **Job Discovery Connectors**: Ingests and normalizes roles from public ATS feeds (Greenhouse, Lever, Ashby), RSS feeds, and manual job descriptions.
- **Hybrid RAG & Explainable Job Matching**: Combines hard search constraints with `pgvector` semantic similarity and lexical matching to explain why a role fits—and what gaps exist.
- **LangGraph Orchestration**: Durable, checkpointed multi-step AI pipelines with human-in-the-loop (HITL) approval gates.
- **Grounded Resume Optimization**: Tailors resume phrasing and ordering strictly from verified candidate evidence (zero fabricated credentials) with side-by-side diffs and PDF/DOCX export.
- **HR Outreach & Application Assistant**: Drafts personalized recruiter outreach and grounded screening question answers behind an explicit approval queue, paired with an application tracker.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | React, TypeScript (strict), Vite, Tailwind CSS, TanStack Query, React Hook Form + Zod |
| **Backend API** | FastAPI (Python 3.12 via `uv`), Pydantic v2, SQLAlchemy 2.0 (async), Alembic |
| **AI & Workflows** | LangGraph (`PostgresSaver`), Hybrid RAG, Provider-agnostic LLM & Embedding adapters |
| **Database & Vectors** | PostgreSQL 16 + `pgvector` |
| **Background Tasks** | Redis 7 + ARQ async workers |
| **Infrastructure** | Docker & `docker-compose` |

---

## Documentation Index

- [PROJECT_BRIEF.md](file:///f:/CareerPilot-AI/PROJECT_BRIEF.md) — Vision, user scope, core capabilities, and non-goals/guardrails.
- [DEVELOPMENT_RULES.md](file:///f:/CareerPilot-AI/DEVELOPMENT_RULES.md) — Engineering standards, AI grounding invariants, security rules, and phase gates.
- [ARCHITECTURE.md](file:///f:/CareerPilot-AI/ARCHITECTURE.md) — System architecture, Mermaid diagram, proposed folder layout, ADRs, and technical risks.
- [DEVELOPMENT_ROADMAP.md](file:///f:/CareerPilot-AI/DEVELOPMENT_ROADMAP.md) — Dependencies and Phase 0–6 implementation roadmap.

---

## Prerequisites (Local Development on Windows)

- **Python 3.12** managed via [`uv`](https://docs.astral.sh/uv/) (`uv 0.11+`)
- **Node.js 24+** & **npm 11+**
- **Docker Desktop** with `docker-compose` (provides PostgreSQL 16 + `pgvector` and Redis 7)
- **Git**

---

## Planned Setup (Starting in Phase 0)

```powershell
# 1. Start infrastructure (PostgreSQL + pgvector, Redis)
docker-compose up -d postgres redis

# 2. Backend setup (Python 3.12 pinned via uv)
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload

# 3. Background worker (separate terminal)
cd backend
uv run arq app.workers.WorkerSettings

# 4. Frontend setup
cd frontend
npm install
npm run dev
```
