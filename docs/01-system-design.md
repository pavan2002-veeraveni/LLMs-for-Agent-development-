# 01 — System Design

## Design Principles

1. **Fail-closed isolation**: Untrusted candidate code never executes on the API host directly and never receives network access. If Docker CLI or daemon is unavailable, execution stops with `SandboxUnavailable`.
2. **Untrusted LLM outputs**: Every provider response is treated as untrusted text until it passes JSON extraction, schema validation, finite numeric bounds checking, and field truncation.
3. **Deterministic scoring**: LLMs only propose per-criterion scores and evidence. Final weighted totals, statuses, and measurement metrics are computed deterministically in Python (`reporting.py`).
4. **Full auditability**: Every lifecycle step, provider retry, timeout, quarantine, reconciliation, budget rejection, and hop-cap stop is persisted both to SQL (`trace_events`) and to JSONL trace files.

## High-Level Architecture

```mermaid
flowchart LR
    User["Operator Browser"] --> UI["React + TypeScript UI\n(Nginx :5173 -> :80)"]
    UI -- "/api/* (same-origin proxy in Docker\nor localhost:8000 in dev)" --> API["FastAPI Service\n(app/main.py :8000)"]
    API --> DB[("PostgreSQL 16 (Compose)\nor SQLite (Local Dev)")]
    API --> FS[("DATA_DIR\nsubmissions / reports / traces")]
    API -- "subprocess.Popen" --> Worker["Assessment Worker\n(app/worker.py)"]
    Worker --> DB
    Worker --> FS
    Worker --> Sandbox["Ephemeral Docker Sandbox\n(--network=none, --read-only)"]
    Worker --> Panel["Multi-Model Panel\n(app/grading.py)"]
    Panel --> OpenAI["OpenAI API\n(grade + reconcile)"]
    Panel --> Anthropic["Anthropic API\n(independent grade)"]
```

## Assessment Execution Lifecycle

```mermaid
sequenceDiagram
    actor Op as Operator
    participant UI as Frontend UI
    participant API as FastAPI (main.py)
    participant DB as Database
    participant W as Worker (worker.py)
    participant SB as Docker Sandbox
    participant LLM as OpenAI / Anthropic

    Op->>UI: Upload candidate .zip + name
    UI->>API: POST /api/assessments
    API->>API: Validate name, extension, size (<=20MB)
    API->>API: unpack_submission() with traversal/symlink/bomb guards
    API->>DB: Insert Assessment row
    API-->>UI: 200 { id, name, status: "ready" }

    UI->>API: POST /api/assessments/{id}/runs?timeout=60
    API->>DB: Insert Run row (status="queued")
    API->>W: Spawn python -m app.worker <run_id>
    API-->>UI: 200 { id, status: "queued" }

    W->>DB: Update Run (status="running")
    W->>W: discover_entry(root) -> ["python"|"node", entry]
    W->>SB: docker run --network=none --read-only ...
    SB-->>W: { status, exit_code, stdout, stderr, duration_seconds }
    W->>W: load_rubric() & validate weight sum == 100

    loop For each criterion (until STEP_CAP)
        W->>LLM: Independent grades (bounded retry, 25s timeout)
        W->>W: validate_grade() (quarantine invalid output)
        alt Disagreement > threshold (20%)
            W->>LLM: reconcile_openai()
            W->>W: validate_grade() -> reconciled or unresolved_disagreement
        else Disagreement <= threshold
            W->>W: Average both vendor scores (preserve raw grades)
        end
        W->>DB: Append TraceEvent + JSONL line
    end

    W->>W: build_report() + save_report() (JSON + Markdown + metrics)
    W->>DB: Save result_json, report_markdown, final status
    UI->>API: Poll GET /api/runs & download /report/{json|markdown}
```

## Database Schema

Schema initialization runs via SQLAlchemy metadata (`Base.metadata.create_all(engine)`) at service and worker startup.

```mermaid
erDiagram
    ASSESSMENTS {
        string id PK "UUID (36)"
        string name "Max 200 chars"
        text submission_path "Absolute path in DATA_DIR"
        datetime created_at "UTC timestamp"
    }

    RUNS {
        string id PK "UUID (36)"
        string assessment_id FK "References assessments.id"
        string status "queued | running | completed | completed_partial | completed_with_grading_errors | failed"
        string rubric_version "Default 1.0"
        text config_json "JSON run options (e.g., timeout)"
        text result_json "Full structured report JSON"
        text report_markdown "Rendered Markdown report"
        text error "Failure summary if failed"
        datetime created_at "UTC"
        datetime started_at "UTC nullable"
        datetime finished_at "UTC nullable"
    }

    TRACE_EVENTS {
        int id PK "Autoincrement"
        string run_id FK "Indexed -> runs.id"
        int sequence "1-based event sequence"
        string event_type "Event kind"
        text event_json "Full JSON event payload"
        datetime created_at "UTC"
    }

    ASSESSMENTS ||--o{ RUNS : "has"
    RUNS ||--o{ TRACE_EVENTS : "emits"
```

## Trust Boundaries & Sandbox Isolation

| Boundary | Enforcement Mechanism |
| --- | --- |
| Upload → Disk | `.zip` extension check, 20 MB upload cap, 2,000 entry cap, 100 MB unpacked cap, rejects `..`, absolute paths, drive letters (`:`), and symlinks |
| Worker → Candidate Code | Ephemeral Docker container (`--rm`, unique `--name`), `--network=none`, `--read-only`, `--tmpfs /tmp:rw,noexec,nosuid,size=32m`, `--memory=256m`, `--cpus=1`, `--pids-limit=64`, `--user=65534:65534`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, read-only bind mount at `/submission`, 64 KB output cap, timeout + `docker rm -f` cleanup |
| Provider → Report | 25s timeout, token budget check before call, fenced JSON extractor, strict numeric/type/bounds validation, `max_hops` step cap, no invented scores on provider outage |
| Secrets → Source | `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` read strictly from environment variables; `.env` and `.env.*` excluded in `.gitignore` and `.dockerignore` |
