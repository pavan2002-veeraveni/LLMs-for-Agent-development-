# 02 — Codebase & Implementation

## Repository Layout

```text
assessment-agent-app/
├── .dockerignore
├── .env.example
├── .gitignore
├── .github/
│   └── workflows/
│       └── ci-cd.yml                  # Single GitHub Actions CI/CD workflow
├── docker-compose.yml                 # db (Postgres 16) + api + frontend stack
├── README.md                          # Setup, commands, test output, reflection
├── docs/                              # Project documentation (this folder)
├── backend/
│   ├── .dockerignore
│   ├── Dockerfile                     # Multi-stage Python 3.11-slim + docker.io CLI
│   ├── requirements.txt               # Exact pinned Python dependencies
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py                  # Env-driven paths, DB URL, limits & budgets
│   │   ├── db.py                      # SQLAlchemy engine, SessionLocal, Base
│   │   ├── models.py                  # Assessment, Run, TraceEvent ORM models
│   │   ├── ingestion.py               # Safe ZIP extraction & entry-point discovery
│   │   ├── rubric_engine.py           # Strict rubric JSON loader & schema validator
│   │   ├── rubric.json                # Machine-readable rubric (15/20/20/25/20 = 100)
│   │   ├── sandbox.py                 # Hardened no-network Docker execution & cleanup
│   │   ├── grading.py                 # Two-vendor panel, validation, retries, reconciliation
│   │   ├── reporting.py               # Weighted score, metrics, JSON/Markdown builder
│   │   ├── worker.py                  # Standalone background worker process per run
│   │   ├── main.py                    # FastAPI REST service
│   │   └── cli.py                     # Unified CLI for Tasks 1–5 & trace generation
│   └── tests/
│       └── test_assessment.py         # 26 pytest unit, integration, and hygiene tests
├── frontend/
│   ├── .dockerignore
│   ├── Dockerfile                     # Multi-stage Node 20 -> Nginx 1.27-alpine
│   ├── nginx.conf                     # /api/ proxy, 25m body limit, SPA fallback, headers
│   ├── index.html
│   ├── package.json
│   ├── package-lock.json
│   ├── tsconfig.json                  # Strict TS (ES2021, isolated typeRoots)
│   ├── vite.config.ts
│   └── src/
│       ├── main.tsx
│       ├── App.tsx                    # Upload, run list, polling, details, downloads
│       ├── style.css
│       └── vite-env.d.ts
├── examples/
│   └── safe_submission/
│       └── agent.py                   # Harmless sample Python submission
├── reports/                           # Generated JSON/Markdown/JSONL run outputs
└── traces/                            # 5 real generated guardrail trace files
```

## Module-by-Module Summary

### Backend (`backend/app/`)

| Module | Key Functions / Classes | Responsibility |
| --- | --- | --- |
| `config.py` | `DATA_DIR`, `DB_URL`, limits | Reads env vars, resolves data subdirectories (`submissions/`, `reports/`, `traces/`), creates them on import. |
| `db.py` | `engine`, `SessionLocal`, `Base` | Configures SQLAlchemy engine (`check_same_thread=False` only for SQLite; `pool_pre_ping=True`). |
| `models.py` | `Assessment`, `Run`, `TraceEvent` | Relational schema with UTC timestamps and sequence-indexed trace events. |
| `ingestion.py` | `unpack_submission()`, `discover_entry()`, `IngestionError` | Rejects empty archives, path traversal, drive letters, symlinks, file-count & byte bombs; detects Python/Node.js entry points (`agent.py`, `main.py`, `app.py`, `index.js`, `main.js`, or first `.py`/`.js`, case-insensitive). |
| `rubric_engine.py` | `load_rubric()`, `validate_rubric()`, `RubricError` | Validates rubric `version`, `name`, non-empty `criteria`, unique IDs, positive numeric `weight`/`max_score`, and exact weight sum `100`. |
| `sandbox.py` | `run_candidate()`, `SandboxUnavailable`, `_force_remove_container()` | Fails closed without Docker; runs candidate code with `--network=none`, `--read-only`, resource caps, 64 KB output cap, timeout, and forced `docker rm -f` cleanup. |
| `grading.py` | `grade_panel()`, `grade_openai()`, `grade_anthropic()`, `reconcile_openai()`, `validate_grade()`, `estimate_tokens()`, `_extract_json_object()` | Estimates tokens, enforces `TOKEN_BUDGET` and `max_hops`, executes up to 2 vendors with exponential-backoff retries (max 3 attempts), fast-fails on config/auth/schema errors, tolerates fenced Markdown JSON, quarantines invalid outputs, averages agreeing vendor scores, and reconciles disagreements above `DISAGREEMENT_THRESHOLD`. |
| `reporting.py` | `build_report()`, `save_report()` | Computes deterministic `sum(weight * score / max_score)`, sets `completed` / `completed_partial` / `completed_with_grading_errors`, builds `metrics` object and Markdown **Measurements** table, saves JSON & Markdown artifacts. |
| `worker.py` | `run_worker(run_id)` | Runs one assessment end-to-end inside a dedicated process (`python -m app.worker RUN_ID`), persists trace events to both DB and JSONL, saves reports to `REPORTS_DIR` and DB. |
| `main.py` | FastAPI `app` | REST API using context-managed `SessionLocal()` sessions, input validation, partial-extract cleanup on upload errors, and `404`/`409` semantics. |
| `cli.py` | `main()` (`rubric`, `ingest`, `assess`, `generate-traces`) | Single documented CLI entry point covering all Topic 17 tasks and generating genuine guardrail trace files. |

### Frontend (`frontend/src/`)

- **`App.tsx`**:
  - Uses `const API = import.meta.env.VITE_API_URL ?? 'http://localhost:8000';` so empty string `""` in Docker builds calls same-origin `/api/*` via Nginx while local `npm run dev` hits `http://localhost:8000`.
  - Polls `/api/runs` every 3 seconds, loads `/api/rubrics` on mount, submits multipart ZIP uploads to `/api/assessments` followed by `POST /api/assessments/{id}/runs`, displays criterion accordions (rationale, evidence, remediation, vendor latencies, disagreement ratio), and downloads JSON/Markdown reports.
- **`tsconfig.json`**: Strict TypeScript (`ES2021` for `String.prototype.replaceAll`, `typeRoots: ["./node_modules/@types"]`, `@types/react` and `@types/react-dom` installed in `devDependencies`).

## Rubric (`backend/app/rubric.json`)

| Criterion ID | Name | Task | Weight | Max Score |
| --- | --- | --- | --- | --- |
| `ingestion` | Ingestion | Task 1 | 15 | 15 |
| `rubric_engine` | Rubric engine | Task 2 | 20 | 20 |
| `multi_model` | Multi-model panel | Task 3 | 20 | 20 |
| `report` | Report | Task 4 | 25 | 25 |
| `guardrails` | Guardrails | Task 5 | 20 | 20 |
| **Total** | | | **100** | **100** |

## Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///<DATA_DIR>/assessment.db` | SQLAlchemy DB connection string (`postgresql+psycopg://...` in Compose) |
| `ASSESSMENT_DATA_DIR` | `<repo>/data` (`/data` in Docker) | Storage root for `submissions/`, `reports/`, `traces/` |
| `OPENAI_API_KEY` | *(unset)* | Required for OpenAI grader and reconciliation |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model ID |
| `ANTHROPIC_API_KEY` | *(unset)* | Required for Anthropic independent grader |
| `ANTHROPIC_MODEL` | `claude-3-5-haiku-latest` | Anthropic model ID |
| `DISAGREEMENT_THRESHOLD` | `0.20` | Normalized score gap triggering reconciliation |
| `SANDBOX_TIMEOUT` | `60` | Default/max candidate execution timeout in seconds |
| `SANDBOX_IMAGE` | `python:3.11-slim` | Sandbox base image for Python submissions (`node:20-slim` for JS) |
| `STEP_CAP` | `30` | Maximum provider/reconciliation hops per run |
| `TOKEN_BUDGET` | `12000` | Max estimated input tokens (`~4 chars/token`) per criterion call |
| `MAX_UPLOAD_BYTES` | `20971520` (20 MB) | Max ZIP upload size |
| `MAX_ARCHIVE_FILES` | `2000` | Max entries inside an uploaded ZIP |
| `MAX_UNPACKED_BYTES` | `104857600` (100 MB) | Max total unpacked submission size |
| `VITE_API_URL` | `http://localhost:8000` (`""` in Docker) | Frontend API base URL at build time |
