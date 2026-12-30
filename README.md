# Assessment Agent (Topic 17 Capstone)

Full-stack agent assessment application built for the Topic 17 practical capstone: an auditable agent that ingests a candidate repository, executes it inside a hardened no-network Docker sandbox, grades it with a multi-vendor LLM panel (OpenAI + Anthropic + optional self-hosted open-source endpoint), reconciles disagreements above a threshold, emits deterministic JSON and Markdown reports with measurements, and records structured traces.

- **Live Deployment (Vercel):** https://assessment-agent-app-navy.vercel.app (API Docs: `/docs`)
- **GitHub Repository:** https://github.com/pavan2002-veeraveni/LLMs-for-Agent-development-

## Architecture

- `frontend/`: React + TypeScript + Vite dashboard served via Nginx (`frontend/Dockerfile`, `frontend/nginx.conf`).
- `backend/app/main.py`: FastAPI upload, run, status, trace, rubric, and report API.
- `backend/app/cli.py`: Single documented CLI entry point to run each Topic 17 task end-to-end.
- `backend/app/worker.py`: Isolated worker process per assessment run.
- `backend/app/ingestion.py`: Safe ZIP unpacking (traversal, symlink, empty-archive, file-count, and unpacked-size guards) and Python/Node.js entry-point detection.
- `backend/app/rubric_engine.py`: Strict loader and schema validator for `rubric.json` (unique IDs, positive `max_score`, weight sum == 100).
- `backend/app/sandbox.py`: Docker-only candidate execution (`--network=none`, `--read-only`, `--tmpfs`, `--memory=256m`, `--cpus=1`, `--pids-limit=64`, `--user=65534:65534`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, bounded output, timeouts, and `docker rm -f` cleanup).
- `backend/app/grading.py`: Two-vendor grading panel (OpenAI + Anthropic) with fenced-JSON parsing, strict grade validation/quarantine, token budget check, hard step cap, bounded exponential-backoff retries, fast-fail on auth/config errors, agreeing-vendor mean scoring, disagreement reconciliation, and token/cost/latency estimates.
- `backend/app/reporting.py`: Deterministic weighted score calculation, `completed` / `completed_partial` / `completed_with_grading_errors` status, measurement metrics block, Markdown Measurement table, and JSON/Markdown persistence.
- `.github/workflows/ci-cd.yml`: Single GitHub Actions CI/CD workflow (backend tests + PostgreSQL 16 smoke check, frontend typecheck/build, full Docker Compose smoke test, and GHCR publish on `main`).

## Documentation

Full technical documentation lives in [`docs/`](./docs/README.md):

- [System Design & Diagrams](./docs/01-system-design.md)
- [Codebase & Implementation](./docs/02-codebase-and-implementation.md)
- [API & CLI Reference](./docs/03-api-and-cli-reference.md)
- [Deployment & CI/CD](./docs/04-deployment-and-cicd.md)
- [Testing & Verification Results](./docs/05-testing-and-results.md)
- [Guardrails, Security & Operations](./docs/06-guardrails-security-and-operations.md)

## Setup & Run Locally (Windows PowerShell)

```powershell
# Backend
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

```powershell
# Frontend (separate terminal)
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. Set `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` in environment variables (never commit `.env`) to enable live grading. Without keys, the app fails fast without inventing scores and writes auditable reports showing provider unavailability.

## Run with Docker Compose

```sh
docker compose up -d --build
```

- Frontend (Nginx + `/api/` reverse proxy): `http://localhost:5173`
- Backend API & OpenAPI docs: `http://localhost:8000/docs`
- PostgreSQL 16: internal Compose service `db`

## Single Documented Commands Per Task (Tasks 1–5)

Run from `backend/` with `.venv` active:

```powershell
# Task 1 — Ingestion & isolated sandbox execution
python -m app.cli ingest ..\examples\safe_submission --timeout 30

# Task 2 — Validate and inspect machine-readable rubric
python -m app.cli rubric

# Task 3 — Two-vendor grading panel on one criterion + evidence JSON
python -m app.cli panel --criterion multi_model --evidence ..\traces\budget-rejection.json

# Tasks 3–5 — Full pipeline (panel grading, JSON/Markdown report, metrics, JSONL trace)
python -m app.cli assess ..\examples\safe_submission --output-dir ..\reports --timeout 30

# Generate real guardrail trace artifacts in traces/
python -m app.cli generate-traces --output-dir ..\traces
```

## API Endpoints

- `GET /api/health`
- `GET /api/rubrics`
- `POST /api/assessments` (multipart: `name`, `file` `.zip`)
- `POST /api/assessments/{assessment_id}/runs?timeout=60`
- `GET /api/runs`, `GET /api/runs/{run_id}`
- `GET /api/runs/{run_id}/trace`
- `GET /api/runs/{run_id}/report/json` and `/markdown`

## Automated Tests & Evidence

```powershell
cd backend
python -m pytest -v
```

Latest test output:

```text
platform win32 -- Python 3.13.15, pytest-8.3.5, pluggy-1.7.0
collected 48 items

tests/test_assessment.py (31 tests: Tasks 1-5 core, guardrails, open-source provider, API, CLI)   PASSED
tests/test_edge_cases_and_adapters.py (17 tests: SDK adapters, boundary/worker/API/CLI/SSRF edge cases) PASSED

======================== 48 passed, 1 warning in 3.12s ========================
```

### Real Docker Sandbox Execution Evidence (`python -m app.cli assess`)

```json
{
  "run_id": "cli-6fba01af",
  "status": "completed_with_grading_errors",
  "total_score": 0.0,
  "max_total": 100,
  "metrics": {
    "criteria_total": 5,
    "criteria_graded": 0,
    "criteria_unscored": 5,
    "completion_rate_pct": 0.0,
    "reconciled_count": 0,
    "disagreement_count": 0,
    "unresolved_count": 0,
    "budget_rejected_count": 0,
    "hops_used": 10,
    "estimated_input_tokens": 400,
    "estimated_cost_usd": 0.0,
    "provider_calls_validated": 0,
    "avg_provider_latency_ms": 0.0,
    "sandbox_duration_seconds": 1.361,
    "sandbox_status": "completed"
  }
}
```

### Secret Hygiene Scan

```text
SECRET_SCAN_CLEAN: 0 hardcoded keys found across backend/app, frontend/src, examples, traces
```

### Generated Guardrail Traces (`traces/`)

All trace files are generated directly by `python -m app.cli generate-traces --output-dir ../traces`:

- `traces/budget-rejection.json` — token budget exceeded before provider call
- `traces/step-cap.json` — hard hop cap stopping the grading loop
- `traces/sandbox-timeout.json` — real Docker container timeout killed at `2.354s` (`timeout=2`, zero leaked containers)
- `traces/sandbox-network-blocked.json` — real Docker `--network=none` proof (`OSError: [Errno 101] Network is unreachable` in `0.71s`)
- `traces/retry-and-quarantine.json` — transient 503 exponential-backoff retry succeeding + out-of-bounds score quarantined
- `traces/disagreement-reconciliation.json` — two-vendor disagreement above 20% reconciled into a balanced score

## Scoring and Limits

- Rubric weights: `15 / 20 / 20 / 25 / 20` (total `100`), validated by `rubric_engine.py`.
- Weighted score formula: `sum(weight * score / max_score)` over scored criteria.
- Panel reconciliation: agreeing two-vendor scores (diff <= `DISAGREEMENT_THRESHOLD`, default `0.20`) are averaged while preserving raw vendor records; disagreements above threshold invoke reconciliation, and unresolved cases stay `score: null`.
- Provider guardrails: 25s timeout, max 3 attempts with exponential backoff (`0.25s`, `0.5s`) for transient failures, immediate fast-fail on auth/config/schema errors, strict JSON & bounds quarantine, `STEP_CAP` default `30`, `TOKEN_BUDGET` default `12000`.
- Sandbox limits: default `60s` timeout, `256 MB` RAM, `1` CPU, `64` PIDs, `no-network`, `read-only` rootfs & bind mount, `no-new-privileges`, `cap-drop=ALL`, `64 KB` output cap, forced `docker rm -f` cleanup on timeout/output limit.
- Upload limits: `20 MB` ZIP cap (`25 MB` Nginx body limit for multipart overhead), `100 MB` unpacked cap, `2000` files cap.

## Reflection

Building an agent that evaluates other agents highlights how quickly trust erodes if execution, grading, and reporting are not strictly separated. My core design principle was **fail-closed determinism**: untrusted candidate code never runs on the host and never receives network access, every model response is treated as untrusted text until it passes strict JSON and numeric bounds validation, and weighted scores are computed strictly in deterministic Python rather than asked of an LLM.

Several subtle bugs surfaced only under thorough testing. First, killing a `docker run` CLI subprocess on timeout does not guarantee the underlying container stops immediately, so I added unique container names and explicit `docker rm -f` cleanup on timeout and output-limit breaches. Second, when two vendors agreed within the 20% threshold, the original panel silently picked the first vendor instead of blending both; averaging agreeing grades while keeping both raw records produces a genuinely multi-vendor score. Third, Anthropic models sometimes wrap JSON in Markdown code fences, so a narrow fenced-JSON extractor prevents spurious parse failures without loosening validation. Fourth, strict TypeScript checking revealed missing `@types/react` / `@types/react-dom` definitions, an `ES2020` vs `ES2021` `replaceAll` mismatch, and unguarded optional array lengths. Fifth, FastAPI route handlers previously opened SQLAlchemy sessions without context managers and returned HTTP 200 empty arrays for unknown trace IDs; switching to context-managed sessions, adding `load_rubric()` validation, cleaning up partially extracted ZIP directories on failure, and returning proper 404/409 responses significantly improved robustness.

Measuring execution via a dedicated `metrics` object and Markdown table—completion rate, hops used, estimated input tokens, estimated cost, average provider latency, disagreement/reconciliation counts, and sandbox duration—replaces vague impressions with reproducible numbers. Key remaining production limitations include authentication/RBAC, dedicated sandbox worker isolation instead of mounting the host Docker socket, Alembic migrations instead of startup `create_all`, persistent queue workers (e.g., Celery/Redis), malware scanning, and exact tokenizer/billing telemetry from live provider APIs.
