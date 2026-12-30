# Assessment Agent — Complete Project Document

**Project:** Topic 17 — Build a Practical LLMs for Agent Development Assessment Agent (Capstone)  
**Repository:** [pavan2002-veeraveni/LLMs-for-Agent-development-](https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-)  
**Live Deployment (Vercel):** [assessment-agent-app-navy.vercel.app](https://assessment-agent-app-navy.vercel.app)  
**Documentation Generated From:** Actual repository source code, configurations, tests, traces, and verified execution outputs (no invented code, metrics, or live provider scores).

---

## 1. Project Overview

### Purpose
**Assessment Agent** ("Assessly" in the UI header) is a full-stack application that ingests a candidate code submission (ZIP archive via the web API or directory/ZIP via the CLI), discovers a Python or Node.js entry point, executes it inside an isolated no-network Docker container, grades execution and file-listing evidence against a machine-readable weighted rubric using a multi-vendor LLM panel (OpenAI, Anthropic, and an optional OpenAI-compatible self-hosted open-source endpoint), reconciles material disagreements, emits deterministic JSON and Markdown reports with measurement metrics, and persists structured execution traces.

### Users
- **Technical assessors / examiners** evaluating agent-development submissions via the React web dashboard or CLI.
- **Developers / candidates** running local self-checks (`python -m app.cli ...` and `python -m pytest -v`) before submission.
- **Automated CI pipelines** validating rubric integrity, unit/integration tests, PostgreSQL 16 schema initialization, frontend compilation, and Docker Compose startup.

### Main Features Implemented
- Safe ZIP archive ingestion with traversal, symlink, absolute-path, drive-letter, empty-archive, file-count, and unpacked-size guards (`backend/app/ingestion.py`).
- Hardened Docker-only candidate execution (`--network=none`, `--read-only`, `--cap-drop=ALL`, `--user=65534:65534`, memory/CPU/PID/output/timeout caps, and `docker rm -f` cleanup) (`backend/app/sandbox.py`).
- Validated machine-readable rubric engine requiring unique IDs, positive `max_score`, and exact weight sum `100` (`backend/app/rubric_engine.py`, `backend/app/rubric.json`).
- Multi-vendor grading panel supporting OpenAI, Anthropic, and optional self-hosted open-source models (Ollama / vLLM / OpenAI-compatible HTTP endpoint) with strict JSON schema/bounds validation, quarantine, retries with exponential backoff, auth/config/URL fast-fail, token budget checks, step cap enforcement, agreeing-score averaging, and disagreement reconciliation (`backend/app/grading.py`).
- Deterministic weighted scoring (`sum(weight * score / max_score)`), status classification (`completed`, `completed_partial`, `completed_with_grading_errors`), structured `metrics` JSON object, and Markdown **Measurements** table (`backend/app/reporting.py`).
- REST API (`backend/app/main.py`), isolated background worker (`backend/app/worker.py`), unified CLI (`backend/app/cli.py`), React + TypeScript dashboard (`frontend/src/App.tsx`), Docker Compose stack (`docker-compose.yml`), GitHub Actions CI/CD (`.github/workflows/ci-cd.yml`), and Vercel Services config (`vercel.json`).

### Scope & Key Assumptions
- **In scope:** Topic 17 Tasks 1–5, all required guardrails, web dashboard, CLI, Dockerfiles/Compose, CI/CD, Vercel deployment, automated tests, and structured traces.
- **Explicitly out of scope / not implemented in this repository:**
  - User authentication, RBAC, and multi-tenant authorization (assumed trusted operator environment).
  - Alembic database migrations (schema is created via SQLAlchemy `Base.metadata.create_all(engine)` on startup).
  - OpenAI-style multi-turn `tools` / `tool_calls` parallel function-calling conversation loop (see Section 6 — this capstone uses structured JSON extraction and deterministic Python orchestration, not parallel LLM tool-calling messages).
  - Live-key LLM billing telemetry (token counts and USD cost use conservative character-to-token estimates, not provider response `usage` payloads).
  - Malware scanning of uploaded ZIPs and automated artifact retention cleanup.
  - Topic 1 Stretch Task integration (+5 bonus marks) — **not implemented**.
  - External deliverables (Loom/YouTube demo video) — **pending / externally owned**.

---

## 2. Requirements and Acceptance Criteria

| Requirement / Criterion | Status | Implementation Location | Evidence |
| --- | --- | --- | --- |
| **Task 1 — Ingestion (15 marks):** Accept repo, detect entry point, execute in sandbox | **Implemented** | [backend/app/ingestion.py](../backend/app/ingestion.py), [backend/app/sandbox.py](../backend/app/sandbox.py), [backend/app/cli.py](../backend/app/cli.py) | Real Docker run (`python -m app.cli ingest`, `exit_code: 0`), `test_ingestion_*` & `test_sandbox_*` in [test_assessment.py](../backend/tests/test_assessment.py) |
| **Task 2 — Rubric engine (20 marks):** Machine-readable weighted rubric & evidence validation | **Implemented** | [backend/app/rubric_engine.py](../backend/app/rubric_engine.py), [backend/app/rubric.json](../backend/app/rubric.json) | `python -m app.cli rubric`, `test_load_default_rubric_is_valid_and_totals_100`, `test_validate_rubric_rejects_invalid_definitions` |
| **Task 3 — Multi-model panel (20 marks):** Two+ vendors, reconcile disagreement > threshold | **Implemented** | [backend/app/grading.py](../backend/app/grading.py), [backend/app/cli.py](../backend/app/cli.py) (`panel` subcommand) | [traces/disagreement-reconciliation.json](../traces/disagreement-reconciliation.json), panel & adapter tests (note: live OpenAI/Anthropic API run not executed in this repo without keys) |
| **Task 4 — Report (25 marks):** Emit JSON + Markdown with score, evidence, remediation | **Implemented** | [backend/app/reporting.py](../backend/app/reporting.py), [backend/app/main.py](../backend/app/main.py) | Local untracked artifacts `reports/assessment-cli-6fba01af.{json,md}`, `test_rubric_grade_validation_and_weighted_report`, `test_report_status_partial_all_failed_and_invalid_rubric` |
| **Task 5 — Guardrails (20 marks):** Token budget, step cap, timeouts, no-network, full trace | **Implemented** | [backend/app/grading.py](../backend/app/grading.py), [backend/app/sandbox.py](../backend/app/sandbox.py), [backend/app/worker.py](../backend/app/worker.py) | All 6 files in [traces/](../traces/), including real Docker proofs `sandbox-timeout.json` and `sandbox-network-blocked.json` |
| **Strict schemas** | **Implemented (JSON response validation)** | `validate_grade()` in [grading.py](../backend/app/grading.py), `validate_rubric()` in [rubric_engine.py](../backend/app/rubric_engine.py) | Note: Pydantic is used by FastAPI; grading/rubric schemas are validated explicitly in Python (not OpenAI `tools` strict JSON Schema definitions) |
| **Dispatch loop** | **Implemented (sequential grading loop)** | `grade_panel()` in [grading.py](../backend/app/grading.py), `run_worker()` in [worker.py](../backend/app/worker.py) | Iterates rubric criteria sequentially and invokes up to 3 grading adapters sequentially (`graders[:3]`) |
| **Parallel tool calls** | **Not implemented / N/A** | — | No `ThreadPoolExecutor`/`asyncio.gather` parallel vendor dispatch or OpenAI parallel `tool_calls` message loop exists |
| **Recoverable errors** | **Implemented** | `grade_panel()` retries, `worker.py` `try/except`, `main.py` HTTP `400`/`404`/`409`/`413`/`500` | `test_panel_retries_transient_error_then_succeeds`, `test_worker_degrades_gracefully_when_sandbox_unavailable`, `test_api_endpoints_and_error_paths` |
| **Secret hygiene** | **Implemented & verified** | Env-only keys in [config.py](../backend/app/config.py) & [grading.py](../backend/app/grading.py); [.gitignore](../.gitignore), [.dockerignore](../.dockerignore) | `test_secret_hygiene_no_hardcoded_keys_in_repo` + repo scan (`SECRET_HITS=0`, `PII_HITS=0`) |
| **Automated tests** | **Implemented & verified** | [backend/tests/test_assessment.py](../backend/tests/test_assessment.py), [backend/tests/test_edge_cases_and_adapters.py](../backend/tests/test_edge_cases_and_adapters.py) | **`48 passed, 1 warning in 3.12s`** |
| **Pinned dependencies** | **Implemented & verified** | [backend/requirements.txt](../backend/requirements.txt), [frontend/package.json](../frontend/package.json), [frontend/package-lock.json](../frontend/package-lock.json) | Exact `==` pins in Python and exact versions (no `^`/`~`) in `package.json` |
| **Traces (`>= 3` structured JSON)** | **Implemented & verified** | [traces/](../traces/) | 6 tracked trace JSON files |
| **README + 300-word reflection** | **Implemented & verified** | [README.md](../README.md) | 305-word reflection, setup, CLI commands, pasted test/scan evidence |
| **Stretch Task (Topic 1 integration, +5)** | **Not implemented** | — | Not wired into a separate Topic 1 agent loop |
| **Loom / YouTube demo video** | **Pending (external)** | — | No video URL present in repository |
| **Public GitHub repository** | **Completed & verified** | Git remote `origin` | Pushed to `main` ([commit `cdc4bc1`](https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-/commit/cdc4bc1)) |

---

## 3. Planning and Design

### Implementation Plan & Key Decisions
1. **Separate untrusted execution from grading:** Candidate code runs inside an ephemeral Docker container with networking disabled, rather than `subprocess.run(["python", entry])` from the starter snippet.
2. **Fail-closed semantics everywhere:**
   - Missing Docker CLI/daemon raises `SandboxUnavailable` rather than falling back to host execution.
   - Missing API keys or invalid provider JSON never produce invented scores; runs complete transparently as `completed_partial` or `completed_with_grading_errors`.
3. **Deterministic scoring formula:** LLMs never compute weighted totals; Python computes `sum(weight * score / max_score)` and all measurement metrics.
4. **Dual deployment support:**
   - **Docker Compose** (Linux / local with Docker socket) uses PostgreSQL 16 + Nginx reverse proxy (`frontend/nginx.conf`).
   - **Vercel Services (Beta)** (`vercel.json`) deploys `frontend` (Vite) and `backend` (FastAPI) together, switching `DATA_DIR` to `/tmp/assessment-data` and running `run_worker()` inline when `VERCEL` is set.
5. **Dual-purpose CLI + Web API:** Both `backend/app/cli.py` and `backend/app/main.py` reuse the exact same domain modules (`ingestion`, `rubric_engine`, `sandbox`, `grading`, `reporting`).
6. **Optional open-source vendor adapter:** `grading.py` includes `grade_opensource()` and `reconcile_opensource()` alongside OpenAI and Anthropic so self-hosted OpenAI-compatible endpoints (e.g., Ollama, vLLM) can participate at zero API cost.

### Known Constraints
- On Vercel Serverless, there is no Docker daemon; candidate execution cleanly records `sandbox_status: "sandbox_unavailable"`, and `/tmp` SQLite storage is ephemeral per instance unless `DATABASE_URL` is configured.
- On Docker Desktop for Windows, mounting host bind paths from inside a sibling API container depends on Docker daemon path mapping; local PowerShell execution (`uvicorn` + `npm run dev`) is the primary route for running live Docker sandboxes on Windows.

### System Architecture Diagram

```mermaid
flowchart LR
    User["Operator Browser"] --> UI["React + TypeScript SPA\n(frontend/src/App.tsx)"]
    UI -- "HTTPS /api/* (Nginx proxy in Docker,\nVercel Services rewrite, or CORS in dev)" --> API["FastAPI Service\n(backend/app/main.py)"]
    CLI["CLI Operator\n(backend/app/cli.py)"] --> Domain
    API --> DB[("SQLAlchemy DB\nPostgreSQL 16 / SQLite")]
    API --> FS[("DATA_DIR\nsubmissions / reports / traces")]
    API -- "Local: subprocess.Popen\nVercel: inline call" --> Worker["Worker\n(backend/app/worker.py)"]
    Worker --> Domain["Domain Modules\ningestion / rubric_engine / sandbox / grading / reporting"]
    Worker --> DB
    Worker --> FS
    Domain --> Sandbox["Ephemeral Docker Container\n(--network=none, --read-only, --cap-drop=ALL)"]
    Domain --> OpenAI["OpenAI API\n(grade + reconcile)"]
    Domain --> Anthropic["Anthropic API\n(grade)"]
    Domain --> OSS["Open-Source Endpoint\n(optional, OpenAI-compatible HTTP)"]
```

### Assessment Execution Workflow Diagram

```mermaid
flowchart TD
    A["Upload .zip (API) or pass path (CLI)"] --> B["Validate upload & unpack safely\n(ingestion.unpack_submission)"]
    B --> C["Detect Python or Node.js entry point\n(ingestion.discover_entry)"]
    C --> D{"Docker CLI & daemon available?"}
    D -- "No" --> E["Fail closed:\nsandbox_unavailable"]
    D -- "Yes" --> F["Run ephemeral container\n(--network=none, caps, timeout)"]
    F --> G["Capture bounded stdout/stderr,\nexit_code, duration, cleanup"]
    E --> H["Load & validate rubric.json\n(weight sum == 100)"]
    G --> H
    H --> I{"Next criterion &\nhops_used < STEP_CAP?"}
    I -- "No" --> M["Build JSON + Markdown report\n& metrics (reporting.build_report)"]
    I -- "Yes" --> J{"estimated_tokens <= TOKEN_BUDGET?"}
    J -- "No" --> K["Trace budget_rejection\n(score=null)"] --> I
    J -- "Yes" --> L["Run graders[:3] sequentially\n(retries, backoff, validation/quarantine)"]
    L --> N{">=2 valid grades &\ndisagreement > threshold?"}
    N -- "Yes" --> O["Reconcile (OpenAI / OSS)\nor mark unresolved_disagreement"] --> I
    N -- "No" --> P["Mean of agreeing grades\nor single grade"] --> I
    M --> Q["Persist to DB + REPORTS_DIR + JSONL trace"]
```

---

## 4. Application Architecture

### Request & Data Flow
1. **Upload:** Operator chooses a `.zip` and name in `frontend/src/App.tsx`, which sends `multipart/form-data` to `POST /api/assessments`.
2. **Ingestion:** `main.py` validates non-empty name, `.zip` suffix, and `<= 20 MB` payload, calls `unpack_submission()`, deletes the temporary ZIP (and extracted folder on failure), and inserts an `Assessment` row.
3. **Run creation:** UI calls `POST /api/assessments/{id}/runs`. `main.py` creates a `Run` (`status="queued"`) and spawns `python -m app.worker <run_id>` locally (or runs `run_worker()` inline when `VERCEL` is set).
4. **Worker execution:** `worker.py` marks the run `running`, discovers the entry point, executes the Docker sandbox (failing closed on `SandboxUnavailable`), loads/validates `rubric.json`, loops criteria calling `grade_panel()`, writes `TraceEvent` rows and JSONL lines after every event, builds and saves JSON + Markdown reports, and updates the `Run` row.
5. **Presentation:** UI polls `GET /api/runs` every 3 seconds, renders status badges, score banner, runtime summary, expandable criterion accordions (rationale, evidence, remediation, vendor scores/latencies, disagreement ratio), and downloads `/api/runs/{id}/report/{json|markdown}`.

### Key Repository Modules

| Path | Responsibility |
| --- | --- |
| [backend/app/config.py](../backend/app/config.py) | Env-driven paths (`DATA_DIR` defaults to `/tmp/assessment-data` on Vercel), `DB_URL`, upload/archive/sandbox/budget limits |
| [backend/app/db.py](../backend/app/db.py) | SQLAlchemy `engine`, `SessionLocal`, `Base` |
| [backend/app/models.py](../backend/app/models.py) | ORM models: `Assessment`, `Run`, `TraceEvent` |
| [backend/app/ingestion.py](../backend/app/ingestion.py) | Safe ZIP unpacking (`IngestionError`) and Python/Node.js entry-point discovery |
| [backend/app/rubric_engine.py](../backend/app/rubric_engine.py) | Strict rubric schema loading/validation (`RubricError`) |
| [backend/app/rubric.json](../backend/app/rubric.json) | 5-criterion weighted rubric (`15 / 20 / 20 / 25 / 20 = 100`) |
| [backend/app/sandbox.py](../backend/app/sandbox.py) | Hardened Docker execution, output cap, timeout, `docker rm -f` cleanup |
| [backend/app/grading.py](../backend/app/grading.py) | OpenAI, Anthropic, and open-source adapters; validation, quarantine, retries, budget/hop caps, reconciliation |
| [backend/app/reporting.py](../backend/app/reporting.py) | Weighted scoring, status logic, `metrics` dict, Markdown **Measurements** table, `save_report()` |
| [backend/app/worker.py](../backend/app/worker.py) | End-to-end single-run worker process with dual SQL + JSONL tracing |
| [backend/app/main.py](../backend/app/main.py) | FastAPI REST API, CORS (`CORS_ORIGINS`), context-managed DB sessions, Vercel inline-worker fallback |
| [backend/app/cli.py](../backend/app/cli.py) | Unified CLI: `rubric`, `ingest`, `panel`, `assess`, `generate-traces` |
| [frontend/src/App.tsx](../frontend/src/App.tsx) | React 19 + TypeScript dashboard (`VITE_API_URL ?? 'http://localhost:8000'`) |
| [frontend/src/style.css](../frontend/src/style.css) | Responsive dashboard styling (15px body, 32px `h1`, 18px `h2`, status pills) |
| [frontend/nginx.conf](../frontend/nginx.conf) | Reverse proxy `/api/` → `http://api:8000`, `25m` upload cap, gzip, security headers, SPA fallback |
| [backend/Dockerfile](../backend/Dockerfile) | Multi-stage `python:3.11-slim` + `/opt/venv` + `docker.io` CLI + `/api/health` `HEALTHCHECK` |
| [frontend/Dockerfile](../frontend/Dockerfile) | Multi-stage `node:20-alpine` → `nginx:1.27-alpine` + `/healthz` `HEALTHCHECK` |
| [docker-compose.yml](../docker-compose.yml) | `db` (`postgres:16-alpine`) + `api` + `frontend` with healthcheck-gated startup |
| [.github/workflows/ci-cd.yml](../.github/workflows/ci-cd.yml) | `backend-test` (w/ PG16), `frontend-build`, `docker-smoke-test`, `publish-images` (GHCR) |
| [vercel.json](../vercel.json) | Vercel Services config routing `/api/*`, `/docs`, `/openapi.json` to FastAPI and `/*` to Vite |

### Logging & Error Handling
- **No dedicated Python `logging` logger configuration** is set up; observability is emitted through structured trace events (SQL `trace_events` table + `JSONL` files) and HTTP status codes/messages.
- Unhandled exceptions inside `worker.py` are caught, truncated (`str(exc)[:500]`), stored in `run.error`, marked `status="failed"`, and traced as `run_failed`. No Python stack traces are returned to API callers.

---

## 5. Data Model and API

### Database Models ([backend/app/models.py](../backend/app/models.py))
- **Migrations:** **None (no Alembic directory).** Tables are created automatically via `Base.metadata.create_all(engine)` on module import in `main.py` and `worker.py`.

| Table | Column | Type / Constraint | Notes |
| --- | --- | --- | --- |
| `assessments` | `id` | `String(36)` PK | UUID |
| | `name` | `String(200)` | Trimmed, non-empty, truncated to 200 chars |
| | `submission_path` | `Text` | Path inside `DATA_DIR/submissions/<id>` |
| | `created_at` | `DateTime(tz=True)` | UTC timestamp |
| `runs` | `id` | `String(36)` PK | UUID |
| | `assessment_id` | `ForeignKey("assessments.id")` | Parent assessment |
| | `status` | `String(32)` | `queued`, `running`, `completed`, `completed_partial`, `completed_with_grading_errors`, `failed` |
| | `rubric_version` | `String(40)` | Default `"1.0"` |
| | `config_json` | `Text` | JSON config (e.g., `{"timeout": 60}`) |
| | `result_json` | `Text` nullable | Serialized JSON report |
| | `report_markdown` | `Text` nullable | Rendered Markdown report |
| | `error` | `Text` nullable | Truncated failure summary |
| | `created_at` / `started_at` / `finished_at` | `DateTime(tz=True)` | UTC timestamps (`started_at`/`finished_at` nullable) |
| `trace_events` | `id` | `Integer` PK autoincrement | Row ID |
| | `run_id` | `ForeignKey("runs.id")` indexed | Parent run |
| | `sequence` | `Integer` | 1-based monotonic order within run |
| | `event_type` | `String(80)` | Event kind |
| | `event_json` | `Text` | Full JSON event object |
| | `created_at` | `DateTime(tz=True)` | UTC timestamp |

### REST API Endpoints ([backend/app/main.py](../backend/app/main.py))

| Method | Route | Purpose | Request | Success Response | Error Responses |
| --- | --- | --- | --- | --- | --- |
| `GET` | `/api/health` | Liveness probe | — | `200 {"status":"ok","service":"assessment-agent"}` | — |
| `GET` | `/api/rubrics` | Return validated rubric | — | `200` rubric JSON | `500` if `RubricError` |
| `POST` | `/api/assessments` | Upload candidate ZIP | Multipart: `name`, `file` (`.zip`, ≤ 20 MB) | `200 {"id","name","status":"ready"}` | `400` blank name / non-ZIP / unsafe or invalid archive; `413` > 20 MB |
| `POST` | `/api/assessments/{assessment_id}/runs` | Queue & start run | Query: `timeout` (clamped `5..180`, default `60`) | `200` `Run` JSON (`queued`, or finished on Vercel) | `404` unknown `assessment_id` |
| `GET` | `/api/runs` | List recent runs | — | `200` list (newest 50 `Run` objects) | — |
| `GET` | `/api/runs/{run_id}` | Fetch one run | Path: `run_id` | `200` `Run` JSON | `404` unknown `run_id` |
| `GET` | `/api/runs/{run_id}/trace` | Fetch ordered trace events | Path: `run_id` | `200` JSON array ordered by `sequence` | `404` unknown `run_id` |
| `GET` | `/api/runs/{run_id}/report/{fmt}` | Download report | Path: `fmt` ∈ `{json, markdown}` | `200` attachment (`assessment-{run_id}.{json|md}`) | `404` unknown run or format; `409` report not ready |

---

## 6. Function Calling / Structured Model Output Implementation

### Honest Architectural Clarification
This repository **does not implement** an OpenAI `tools` / `tool_calls` multi-turn function-calling conversation loop, assistant `tool_calls` messages, matching `role: "tool"` messages, or parallel tool-call dispatch. Instead, it uses:
1. **Deterministic Python orchestration** (`worker.py` / `cli.py`) invoking one external execution tool (`sandbox.run_candidate` via Docker CLI).
2. **Structured single-turn JSON grading calls** (`grade_openai`, `grade_anthropic`, `grade_opensource`, `reconcile_openai`, `reconcile_opensource`) where OpenAI uses `response_format={"type": "json_object"}` and Anthropic / open-source endpoints instruct the model to return a JSON object.

### Expected Structured Grade Contract (Validated in `validate_grade()`)
There is no separate JSON Schema file passed to providers; validation is enforced in Python in [backend/app/grading.py](../backend/app/grading.py):

| Field | Required | Type / Constraint | Truncation / Handling |
| --- | :---: | --- | --- |
| `score` | Yes | `int \| float` (not `bool`), finite (`math.isfinite`), `0 <= score <= criterion["max_score"]` | Rounded to 2 decimal places (`float`) |
| `rationale` | Yes | `str` | Truncated to `1200` chars |
| `evidence` | Yes | `list` | Max `10` items; each converted to `str` and truncated to `300` chars |
| `remediation` | Yes | `str` | Truncated to `1000` chars |

*(No strict enum fields exist on provider grade outputs.)*

### Handling of Invalid Calls, Parsing Errors & Exceptions
- **Multiple graders:** `grade_panel()` loops **sequentially** over `graders[:3]` (not in parallel).
- **Unknown tools:** Not applicable (no LLM-chosen tool registry exists).
- **Malformed JSON / fenced output:** `_extract_json_object()` strips optional ```` ```json ... ``` ```` fences, rejects invalid JSON or non-dict values with `ProviderError("... schema validation ...")`, and triggers `quarantined_invalid_output`.
- **Malformed open-source HTTP envelopes:** `_extract_openai_compatible_content()` catches `ValueError`, `KeyError`, `IndexError`, `TypeError`, and non-string content, raising `ProviderError("... quarantined")`.
- **Out-of-bounds / invalid types:** `validate_grade()` rejects `bool`, `NaN`, `Inf`, negative/over-max scores, non-string rationale/remediation, and non-list evidence with `ProviderError("... quarantined")`.
- **Unsafe dispatch & traceback leakage:** Candidate code executes strictly inside Docker with `--network=none` and `--read-only` (no host shell eval). Provider and worker exceptions are caught, truncated (`[:250]`–`[:500]`), and logged as messages—Python tracebacks are never serialized into API responses or reports.

---

## 7. Reliability, Security, and Observability

| Control | Implemented Behavior | Location | Gap / Partial Note |
| --- | --- | --- | --- |
| **Step / hop cap** | `STEP_CAP` default `30`; checked before each criterion, provider call, retry, and reconciliation | `config.py`, `grading.py`, `worker.py`, `cli.py` | Complete |
| **Timeout** | Provider calls: `25s` (`max_retries=0` on SDK clients). Sandbox: default `60s` (`5..180` via API), kills CLI + `docker rm -f <name>` | `grading.py`, `sandbox.py` | Complete |
| **Retry & backoff** | Max `3` attempts; exponential backoff `0.25s`, `0.5s`; fast-fails on `PERMANENT_ERROR_MARKERS` (`not configured`, `validation`, `schema`, `authentication`, `invalid api key`, `invalid_api_key`, `unauthorized`, `401`, `403`, `permission`, `bad request`, `invalid url`, `unsupported scheme`) | `grading.py` | No jitter added to backoff |
| **Token budget** | `TOKEN_BUDGET` default `12000`; `estimate_tokens(evidence)` (`~4 chars/token`) rejects oversized evidence before calling providers | `grading.py` | Estimates `evidence` only (excludes prompt wrapper text and output tokens) |
| **Output budget** | Sandbox caps each stream (`stdout`, `stderr`) at `64 KB` (`MAX_OUTPUT_BYTES`), returning `output_limit` and trimming stored tails (`stdout[-4000:]`, `stderr[-2000:]`); LLM `max_tokens=700` | `sandbox.py`, `grading.py` | Complete |
| **Final-output validation** | Every provider and reconciliation response passes `validate_grade()` before scoring | `grading.py` | Complete |
| **Secret hygiene** | Keys read only via `os.getenv()`; `.env` and `.env.*` excluded in `.gitignore` and `.dockerignore`; `SECRET_HITS=0`, `PII_HITS=0` | `grading.py`, `config.py` | No dedicated runtime secret-redaction filter on candidate `stdout`/`stderr` if a candidate deliberately prints env secrets (though candidate containers receive no host env vars) |
| **URL SSRF guard** | `_validate_base_url()` enforces `http`/`https` + non-empty host on `OPENSOURCE_BASE_URL` | `grading.py` | Does not block private/loopback IPs (intentional, to allow local Ollama at `http://localhost:11434/v1`) |
| **API auth / rate limiting** | **Not implemented** | `main.py` | Intended for trusted operator environments only |

### Structured Trace Format & Tracked Examples
Every trace event contains: `run_id`, `sequence` (1-based), `timestamp` (UTC ISO-8601), `type`, plus event-specific fields (`provider`, `attempt`, `delay_seconds`, `latency_ms`, `disagreement_ratio`, `threshold`, `limit`, `hops_used`, `estimated_tokens`, `token_budget`, `container_name`, `exit_code`, `duration_seconds`, `error`).

Tracked sanitized trace files in `traces/`:
- [traces/budget-rejection.json](../traces/budget-rejection.json) — generated by `cli generate-traces` (`estimated_tokens: 12028 > token_budget: 12000`)
- [traces/step-cap.json](../traces/step-cap.json) — generated by `cli generate-traces` (`limit: 1`, `hops_used: 1`)
- [traces/sandbox-timeout.json](../traces/sandbox-timeout.json) — **real Docker container** killed at `2.354s` (`timeout_seconds: 2`, `0` leaked containers)
- [traces/sandbox-network-blocked.json](../traces/sandbox-network-blocked.json) — **real Docker container** verifying `--network=none` (`OSError: [Errno 101] Network is unreachable`, `0.71s`)
- [traces/retry-and-quarantine.json](../traces/retry-and-quarantine.json) — generated by `cli generate-traces` (transient 503 retry succeeding on attempt 2 + out-of-bounds score `999` quarantined)
- [traces/disagreement-reconciliation.json](../traces/disagreement-reconciliation.json) — generated by `cli generate-traces` (`disagreement_ratio: 0.7 > 0.2`, reconciled to `12.0`)

---

## 8. Frontend Experience

Implemented as a single-view React 19 + TypeScript workspace ([frontend/src/App.tsx](../frontend/src/App.tsx), [frontend/src/style.css](../frontend/src/style.css)):
- **Sidebar:** Brand (`Assessly`), `Assessments` count badge, `New assessment` shortcut, Sandbox Protection info card, workspace footer.
- **Topbar & Stats:** Breadcrumb, manual refresh button, 3 KPI cards (`Total runs`, `Completed`, `In progress`).
- **Upload Panel:** Assessment name input, `.zip` file picker (20 MB hint), `Run assessment` button (disabled while busy or no file), error alert banner, success toast (cleared on new submit/error).
- **Recent Assessments List:** Status pills (`queued`, `running` w/ pulse dot, `completed`, `completed partial`, `completed with grading errors`, `failed`, `unresolved disagreement`), score, timestamp, and empty state (`No assessments yet`).
- **Run Details Panel:** Weighted score banner (`total_score / max_total`, guarded percentage ring preventing `NaN%`), runtime/exit-code/sandbox status summary, JSON & Markdown download buttons, pending/failed banner when no result exists, and expandable per-criterion accordions displaying rationale, evidence bullets, remediation, provider grades/latencies, and disagreement percentage.
- **Screenshots:** **None are committed in the repository** (verified via recursive image search).

---

## 9. Setup and Execution

### Prerequisites
- Python `3.10+` (verified locally on Python `3.13.15`; Docker image and CI use `3.11`)
- Node.js `18+` (verified locally on `v24.13.0`; Docker image and CI use `20`)
- Docker Desktop / Docker Engine (required for isolated candidate execution; app fails closed if absent)

### Environment Variables (Names Only)
`DATABASE_URL`, `ASSESSMENT_DATA_DIR`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `OPENSOURCE_BASE_URL`, `OPENSOURCE_MODEL`, `OPENSOURCE_API_KEY`, `DISAGREEMENT_THRESHOLD`, `SANDBOX_TIMEOUT`, `SANDBOX_IMAGE`, `STEP_CAP`, `TOKEN_BUDGET`, `MAX_UPLOAD_BYTES`, `MAX_ARCHIVE_FILES`, `MAX_UNPACKED_BYTES`, `CORS_ORIGINS`, `VITE_API_URL`.

*(No database migrations exist; tables are created automatically on startup.)*

### Local Installation & Startup (Windows PowerShell)
```powershell
# Backend setup & server
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend setup & dev server (separate terminal)
cd frontend
npm install
npm run dev
```

### Docker Compose Startup
```sh
docker compose up -d --build
# Frontend: http://localhost:5173 | API docs: http://localhost:8000/docs
```

### CLI Commands (from `backend/` with `.venv` active)
```powershell
python -m app.cli ingest ..\examples\safe_submission --timeout 30
python -m app.cli rubric
python -m app.cli panel --criterion multi_model --evidence ..\traces\budget-rejection.json
python -m app.cli assess ..\examples\safe_submission --output-dir ..\reports --timeout 30
python -m app.cli generate-traces --output-dir ..\traces
```

### Mocked vs. Real Provider Execution
- **Mocked / no-key mode:** Tests (`python -m pytest -v`) and `cli generate-traces` use in-process fakes/mocks and never call paid LLM APIs. Running `cli assess` without keys executes the real Docker sandbox and emits a graceful `completed_with_grading_errors` report with zero invented scores.
- **Real provider mode:** Export `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY` (or `OPENSOURCE_BASE_URL` + `OPENSOURCE_MODEL` for Ollama/vLLM) in your environment before running `cli assess`, `cli panel`, or `uvicorn`.

---

## 10. Testing and Verification

### Test Files
- [backend/tests/test_assessment.py](../backend/tests/test_assessment.py) — **31 tests:** Task 1 ingestion/sandbox (Python & JS discovery, empty ZIP, traversal, symlink, file-count/byte limits, missing script, fail-closed Docker, isolation flags, timeout cleanup, 64 KB output limit), Task 2 rubric loading & invalid schemas, Task 3 panel averaging, reconciliation, unresolved disagreement, fenced JSON, quarantine, missing keys, open-source provider (5 tests), Task 4 weighted reports/partial/failed/invalid rubric, Task 5 budget rejection, hop cap, retries/backoff, timeout exhaustion, auth fast-fail, quarantine trace, secret hygiene, FastAPI `TestClient` integration, and CLI end-to-end.
- [backend/tests/test_edge_cases_and_adapters.py](../backend/tests/test_edge_cases_and_adapters.py) — **17 tests:** mocked `OpenAI`/`Anthropic`/`reconcile_openai` SDK adapters (`timeout=25`, `max_retries=0`, fenced JSON), exact threshold boundary (`0.20`), single-vendor survival, step cap blocking reconciliation, field truncation caps, absolute/drive-letter ZIP paths, entry priority (`src/agent.py`), worker unknown/failed/no-Docker paths, API `413`/`404`/`500`/CORS/attachment headers, CLI `panel`, open-source invalid URL scheme & malformed response quarantine, and custom reconciler model preservation.
- *Tests NOT applicable because features don't exist:* parallel tool-call tests and unknown-tool-name dispatch tests.

### Automated Verification Results
- **Command:** `cd backend; .\.venv\Scripts\python.exe -m pytest -v`
- **Result:** **`48 passed, 1 warning in 3.12s`** (warning: Starlette `TestClient` `anyio.abc.BlockingPortal` deprecation).
- **Python syntax check:** `python -m compileall -q app tests` → exit `0`.
- **Frontend build:** `npm run build --prefix frontend` (`tsc -b && vite build`) → passed (`dist/index.html`, CSS, JS emitted).
- **Docker:** `docker compose config --quiet` → exit `0`; `docker compose build` → both `assessment-agent-app-api` and `assessment-agent-app-frontend` built cleanly.
- **Secret & PII scan:** `SECRET_HITS=0`, `PII_HITS=0` across `backend/app`, `backend/tests`, `frontend/src`, `examples`, `traces`, `docs`, `vercel.json`, `docker-compose.yml`, `README.md`.
- **GitHub Actions CI/CD:** Runs [`52814796775`](https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-/actions/runs/52814796775) (`a5fe3a6`), [`52816549573`](https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-/actions/runs/52816549573) (`5aaae04`), and [`52817727639`](https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-/actions/runs/52817727639) (`a22ee07`) passed all 5 jobs (`Backend Tests & DB Smoke Check` w/ PG16, `Frontend Typecheck & Build`, `Docker Compose Build & Smoke Test`, and GHCR publishes). Latest push `cdc4bc1` run [`52818222349`](https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-/actions/runs/52818222349) was in progress at writing time.

### Manual Checks (Separate from Automated Tests)
- Real Docker sandbox execution of `examples/safe_submission/agent.py` via `python -m app.cli ingest` → `exit_code: 0`, `stdout: "assessment demo candidate: ready\n"`.
- Real Docker timeout test (`timeout=2`, `time.sleep(10)`) → `status: "timeout"`, `duration_seconds: 2.354`, `0` leftover `assessment-sandbox-*` containers.
- Real Docker `--network=none` test → `exit_code: 0`, `stdout: "NETWORK_BLOCKED: OSError: [Errno 101] Network is unreachable\n"`, `duration_seconds: 0.71`.
- Live HTTP probes against Vercel (`https://assessment-agent-app-navy.vercel.app`) → `/`, `/api/health`, `/api/rubrics`, `/api/runs`, `/docs` all returned `200 OK`; `vercel logs -q level:error --since 10m` returned `0` records.
- Local live servers smoke-checked on `http://127.0.0.1:8017` and `http://127.0.0.1:5178` → `200 OK` (alternate ports used because `8000`/`5173` were occupied by other Docker containers).

---

## 11. Results and Evidence

| Measurement | Observed Value | Source |
| --- | --- | --- |
| Automated test count | `48 passed, 0 failed, 1 warning` (`3.12s`) | Local `pytest -v` |
| Tracked guardrail traces | `6` JSON files | [traces/](../traces/) |
| Real Docker sandbox run (`cli-6fba01af`, cached) | `exit_code: 0`, `1.361s`, `status: completed` | Local untracked `reports/assessment-cli-6fba01af.json` |
| Real Docker sandbox timeout test | `status: timeout`, `2.354s` (`timeout=2`), `0` leaked containers | [traces/sandbox-timeout.json](../traces/sandbox-timeout.json) |
| Real Docker `--network=none` test | `OSError: [Errno 101] Network is unreachable`, `0.71s` | [traces/sandbox-network-blocked.json](../traces/sandbox-network-blocked.json) |
| `cli-6fba01af` hops / est. input tokens / cost | `10` hops, `400` est. tokens, `$0.00` (no keys configured) | Local untracked `reports/assessment-cli-6fba01af.json` |
| Secret / PII scan hits | `0` / `0` | PowerShell regex scan |
| Live provider latency, real API token usage, real failure rate | **Not collected** | No live OpenAI/Anthropic/Ollama keys configured in this environment |
| Frontend bundle size | `index.html` `0.40 kB`, CSS `10.65 kB`, JS `205.00 kB` | `npm run build --prefix frontend` |

*(Note: `reports/assessment-cli-6fba01af.{json,md}` and `reports/trace-cli-6fba01af.jsonl` are local verification artifacts ignored by `.gitignore` and are not tracked on GitHub.)*

---

## 12. Limitations and Improvements

Ordered by priority:
1. **Dedicated sandbox worker isolation (High):** Docker Compose mounts `/var/run/docker.sock` inside the API container (running as root), and Vercel Functions have no Docker daemon at all. Move candidate execution to an isolated worker service (Firecracker, gVisor, or Kubernetes Jobs) reached over an authenticated queue.
2. **Authentication, RBAC & rate limiting (High):** The API currently has no login/authorization or upload rate limits. Add OIDC/JWT auth and per-tenant isolation before public multi-user operation.
3. **Persistent database & live provider run (High):** Vercel currently falls back to ephemeral `/tmp` SQLite without `DATABASE_URL` and has no LLM API keys configured. Attach Neon/Postgres and configure provider keys to collect real scored reports and billing `usage` telemetry.
4. **Alembic migrations & durable job queue (Medium):** Replace `Base.metadata.create_all(engine)` with Alembic migrations and replace `subprocess.Popen` with a durable queue (Redis/Celery, RQ, or Temporal).
5. **Exact token/cost accounting & retry jitter (Medium):** Replace the `~4 chars/token` heuristic with provider `usage` fields, include prompt wrapper/output tokens in budget checks, and add jitter to exponential backoff.
6. **Malware scanning, retention & observability (Medium):** Add static/ClamAV scanning on unpacked ZIPs, TTL artifact cleanup, structured Python logging, and Vercel log drains.
7. **Topic 1 Stretch Task & UI tests (Low):** Wire `app.cli` into a Topic 1 agent loop and add Playwright/Vitest frontend component tests.

---

## 13. Reflection

Building an agent that evaluates other agents reinforced how quickly reliability degrades when execution, grading, and scoring are not strictly separated. My guiding design decision was fail-closed determinism: untrusted candidate code never executes on the host and never receives network access, every model response is treated as untrusted text until validated in Python, and final weighted scores and measurement metrics are calculated deterministically rather than generated by an LLM.

Testing uncovered several concrete defects that code reading alone missed. Killing a `docker run` CLI subprocess on timeout does not guarantee the underlying container stops immediately, so I added unique container names and explicit `docker rm -f` cleanup—later confirmed against real Docker Desktop containers with zero leaked instances. In the grading panel, agreeing two-vendor scores previously dropped the second vendor instead of averaging both; open-source HTTP errors with missing JSON keys could bypass quarantine tracing; and custom reconcilers could be mislabeled as open-source models. On the frontend, strict TypeScript checking surfaced missing React type definitions, an `ES2020` `replaceAll` mismatch, unguarded optional arrays, and a potential `NaN%` score ring when `max_total` is zero. Scaling typography up from `8px–12px` to readable web-app sizes (`12px–15px` body, `32px` headings) markedly improved usability.

Equally important was keeping evidence honest. Separating mocked adapter tests, simulated CLI guardrail traces, and real Docker timeout/network-isolation runs ensures reviewers know exactly what was proven live versus what awaits external keys. The main remaining gaps are production-grade concerns: dedicated sandbox workers instead of mounting the host Docker socket or relying on Vercel serverless without Docker, authentication/RBAC, Alembic migrations, durable queues, exact provider billing telemetry, and live multi-vendor runs using configured API keys. Addressing those in priority order—starting with isolated sandbox workers, authentication, and live provider telemetry—turns this verified capstone into a resilient, auditable, multi-tenant assessment platform ready for production teams.

---

## 14. Submission Checklist

- [x] Project folder with all source files (`backend/app/`, `frontend/src/`, `examples/`)
- [x] Exact pinned dependencies (`backend/requirements.txt`, `frontend/package.json`, `frontend/package-lock.json`)
- [x] `traces/` folder with at least 3 structured JSON traces (**6 tracked files**)
- [x] `tests/` folder with passing tests (**48 passed in 3.12s**) and output pasted in [README.md](../README.md)
- [x] [README.md](../README.md) with setup commands, per-task commands, and 305-word reflection
- [x] Project documentation ([docs/](../docs/README.md) + this complete document)
- [x] Zero API keys, tokens, or personal data (`SECRET_HITS=0`, `PII_HITS=0`)
- [x] Public GitHub repository pushed (`main`, latest commit `cdc4bc1`)
- [x] Live Vercel deployment verified (`https://assessment-agent-app-navy.vercel.app`)
- [ ] **Pending:** Live-key scored report (requires `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` or `OPENSOURCE_BASE_URL`)
- [ ] **Pending (external):** Loom / YouTube demo video
- [ ] **Not implemented (optional bonus):** Topic 1 Stretch Task (+5 marks)

---

## Assessor-Facing Summary

- **What works:** Safe ZIP ingestion, real Docker `--network=none` sandbox execution with timeout cleanup, validated rubric engine, multi-vendor grading panel (OpenAI, Anthropic, optional open-source HTTP) with averaging/reconciliation/retries/quarantine/budgets/step caps, deterministic JSON & Markdown reporting with measurement tables, dual SQL + JSONL tracing, React dashboard, Docker Compose, GitHub Actions CI/CD, and Vercel deployment.
- **What was verified:** `48` passing automated tests, Python `compileall`, frontend `tsc -b && vite build`, local Docker Compose image builds, real Docker execution/timeout/network-block proofs, zero secret/PII scan hits, GitHub Actions CI/CD green runs on `a5fe3a6`/`5aaae04`/`a22ee07`, and live Vercel endpoint probes (`200 OK`, `0` error logs).
- **What remains incomplete:** Live provider API run (no keys present), persistent DB on Vercel, Docker execution inside Vercel serverless (fails closed), authentication/RBAC, Alembic migrations, parallel LLM tool-calling loops (not used by this architecture), committed UI screenshots, Topic 1 Stretch Task, and the external Loom/YouTube demo video.
