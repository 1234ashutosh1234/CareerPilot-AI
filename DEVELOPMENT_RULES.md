# CareerPilot AI — Development Rules

These engineering rules apply to all human and AI contributors working on **CareerPilot AI**. No feature code should bypass these standards.

---

## 1. Architecture & Code Organization

1. **Strict Layer Separation (Backend)**:
   - `api/` (FastAPI routers): HTTP request/response mapping, auth dependencies, status codes only. **No raw SQL or LLM prompts in routers.**
   - `services/`: Business logic, orchestration triggers, domain validation.
   - `repositories/`: Database queries and `pgvector` retrieval strictly scoped by `user_id`.
   - `agents/` (LangGraph): Graph definitions, state schemas, nodes, and HITL interrupt points.
   - `connectors/`: Isolated job-source adapters implementing a common `JobConnector` protocol.
2. **Feature-Oriented Frontend**:
   - Organize React code by domain feature (`features/auth`, `features/profile`, `features/jobs`, `features/resume`, `features/outreach`, `features/applications`) plus shared UI primitives (`components/ui`) and typed API clients (`lib/api`).
3. **No Duplicate Logic**:
   - Shared schemas, retry logic, embedding utilities, and error types must live in dedicated shared modules rather than being copy-pasted across services.

---

## 2. Python & Backend Standards

1. **Runtime & Package Management**:
   - Pin Python **3.12** via `.python-version` and manage environments strictly with **`uv`** (`uv sync`, `uv run ...`). Avoid relying on system/Windows Store Python aliases or unpinned Python 3.14+ until all ML/DB wheels are verified.
2. **Async-First I/O**:
   - Use async SQLAlchemy 2.0 (`asyncpg` or `psycopg[async]`), `httpx.AsyncClient`, and async Redis clients (`redis.asyncio`). Never block the FastAPI event loop with synchronous network calls or heavy CPU PDF parsing (offload heavy jobs to background workers or threadpools).
3. **Strict Validation & Migrations**:
   - All API payloads, LLM structured outputs, and settings must use **Pydantic v2** models (`pydantic-settings` for environment config).
   - Every schema change requires a reversible **Alembic** migration. Never modify database tables manually in code without a migration.
4. **Code Quality Tooling**:
   - Lint & format with `ruff`.
   - Type-check with `mypy` (or `pyright`) on `app/`.
   - Test with `pytest` + `pytest-asyncio` using isolated test transactions/containers.

---

## 3. TypeScript & Frontend Standards

1. **Strict TypeScript**:
   - `"strict": true` in `tsconfig.json`; forbid `any` unless wrapped in a documented boundary parser.
2. **Server State vs UI State**:
   - Use **TanStack Query** for all backend API data fetching, caching, and polling/status invalidation.
   - Keep form state validated with **React Hook Form + Zod** schemas matching backend OpenAPI contracts.
3. **Accessibility & Responsiveness**:
   - All interactive workflows (resume diff review, outreach approval, job pipeline) must support keyboard navigation and clear loading/error/empty states.
4. **Tooling**:
   - ESLint + Prettier + `tsc --noEmit` + Vitest must pass before completing any frontend phase.

---

## 4. AI, LangGraph & RAG Rules

1. **Truthfulness & Grounding Invariant (Non-Negotiable)**:
   - Resume optimization and application Q&A prompts MUST instruct the model to use **only** retrieved `CandidateEvidence` and `CandidateProfile` records.
   - Every tailored bullet or Q&A answer must attach `source_evidence_ids` (or flag `[MISSING_EVIDENCE: user input required]` when the candidate lacks a requested skill).
2. **Human-in-the-Loop (HITL) Gates**:
   - Any graph node that finalizes an external outreach email/message or prepares an external application submission MUST transition through a LangGraph `interrupt` / database `PENDING_APPROVAL` state requiring explicit user confirmation.
3. **Provider Abstraction**:
   - Wrap LLM chat completion and embedding calls behind internal `LLMProvider` and `EmbeddingProvider` interfaces so OpenAI, Anthropic, Gemini, or local Ollama models can be swapped via configuration without rewriting business logic.
4. **Structured Outputs & Resilience**:
   - Use schema-enforced structured outputs for parsing, match explanations, and resume diffs.
   - Configure explicit timeouts, bounded retries with exponential backoff, and token/cost logging per `workflow_run_id`.
5. **Prompt Injection Defense**:
   - Treat all external job descriptions, scraped HTML/JSON, and uploaded PDF/DOCX text as **untrusted data**. Strip/sanitize HTML, isolate untrusted text inside explicit XML/delimiter tags in prompts, and never grant LLM nodes arbitrary tool execution over unvalidated external inputs.

---

## 5. Security, Privacy & Data Isolation

1. **Tenant Isolation**:
   - Every user-owned table and every `pgvector` similarity search MUST filter by `user_id = current_user.id` at the repository boundary.
2. **Authentication & Secrets**:
   - Store password hashes using `argon2` or `bcrypt`.
   - Short-lived JWT access tokens + rotating refresh tokens (hashed in DB or Redis allowlist/denylist).
   - Never commit `.env` files, API keys, or sample user resumes containing real PII to Git. Provide `.env.example` only.
3. **File Upload Safety**:
   - Enforce strict MIME type, magic-byte validation, and max file-size limits (e.g., 10 MB) on resume uploads. Store uploaded files with randomized UUID keys, never raw user filenames.

---

## 6. Background Jobs & Connector Ethics

1. **Idempotent Tasks**:
   - Redis background tasks (ingestion, embedding generation, batch matching) must be idempotent and safe to retry.
2. **Respectful Ingestion**:
   - Job connectors must respect rate limits, `Retry-After` headers, and API terms. Do not implement CAPTCHA solvers, stealth browser evasion, or unauthorized scraping.

---

## 7. Git Workflow & Definition of Done

1. **Commit Discipline**:
   - Use Conventional Commits (`feat:`, `fix:`, `chore:`, `docs:`, `refactor:`, `test:`).
   - Keep commits scoped to a single logical change.
2. **Phase Gate Checklist**:
   A phase or feature is only complete when:
   - [ ] Unit and integration tests cover new logic and edge cases.
   - [ ] Linters and type checks pass cleanly (`ruff`, `mypy`, `tsc`, `eslint`).
   - [ ] Database migrations apply cleanly forward and backward.
   - [ ] API documentation (OpenAPI) and relevant Markdown docs are updated.
   - [ ] No secrets, dead code, or unverified claims are introduced.
