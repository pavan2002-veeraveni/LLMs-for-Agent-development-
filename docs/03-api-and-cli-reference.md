# 03 — API & CLI Reference

## REST API (`backend/app/main.py`)

Interactive OpenAPI docs are available at `http://localhost:8000/docs`.

| Method | Path | Parameters / Body | Responses |
| --- | --- | --- | --- |
| `GET` | `/api/health` | — | `200 {"status": "ok", "service": "assessment-agent"}` |
| `GET` | `/api/rubrics` | — | `200` validated rubric JSON; `500` if rubric file is invalid |
| `POST` | `/api/assessments` | Multipart form: `name` (non-empty string), `file` (`.zip`, ≤ 20 MB) | `200 {"id", "name", "status": "ready"}`; `400` blank name / non-ZIP / invalid or unsafe archive; `413` exceeds size limit |
| `POST` | `/api/assessments/{assessment_id}/runs` | Query: `timeout` (int, clamped to `5..180`, default `60`) | `200` queued `Run` JSON; `404` unknown `assessment_id` |
| `GET` | `/api/runs` | — | `200` array of up to 50 recent `Run` records (newest first) |
| `GET` | `/api/runs/{run_id}` | Path: `run_id` | `200` `Run` JSON; `404` unknown `run_id` |
| `GET` | `/api/runs/{run_id}/trace` | Path: `run_id` | `200` ordered array of trace event objects; `404` unknown `run_id` |
| `GET` | `/api/runs/{run_id}/report/{fmt}` | Path: `fmt` ∈ `{json, markdown}` | `200` attachment download (`assessment-{run_id}.{json|md}`); `404` unknown run or invalid format; `409` report not ready |

### Run Status Values

| Status | Meaning |
| --- | --- |
| `queued` | Created in DB and worker process spawned |
| `running` | Worker is executing sandbox or grading criteria |
| `completed` | All criteria in rubric received a validated grade |
| `completed_partial` | At least one criterion graded, at least one unscored (e.g., unresolved disagreement or budget rejection) |
| `completed_with_grading_errors` | Run finished gracefully, zero criteria received a valid grade (e.g., no API keys configured) |
| `failed` | Unhandled worker error (summary stored in `run.error`) |

### Sample `metrics` Block Inside Report JSON

```json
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
```

## CLI Reference (`backend/app/cli.py`)

Run from `backend/` with `.venv` active (`python -m app.cli <subcommand>`):

| Command | Purpose |
| --- | --- |
| `python -m app.cli rubric [--file <path>]` | **Task 2**: Load, strictly validate, and print rubric JSON |
| `python -m app.cli ingest <path_or_zip> [--timeout 60] [--no-sandbox]` | **Task 1**: Unpack/inspect repository, detect entry point, execute in hardened Docker sandbox |
| `python -m app.cli panel --criterion <id> --evidence <file.json>` | **Task 3**: Run two-vendor panel (OpenAI + Anthropic + reconciliation) on one criterion |
| `python -m app.cli assess <path_or_zip> [--output-dir ../reports] [--timeout 60] [--no-sandbox]` | **Tasks 1–5**: Run full pipeline and write `assessment-*.json`, `assessment-*.md`, and `trace-*.jsonl` |
| `python -m app.cli generate-traces [--output-dir ../traces]` | **Task 5**: Execute real guardrail code paths and emit 5 structured JSON trace artifacts |

## Worker CLI (`backend/app/worker.py`)

```powershell
python -m app.worker <RUN_ID>
```

Launched automatically by `POST /api/assessments/{assessment_id}/runs` as a detached subprocess.

## Frontend Reverse Proxy Contract (`frontend/nginx.conf`)

When running via Docker Compose:
- `GET /healthz` → `200 ok` (Nginx container healthcheck)
- `/api/*` → proxied to `http://api:8000` (`proxy_read_timeout 120s`, `client_max_body_size 25m`)
- `/assets/*` → static hashed assets with `Cache-Control: public, immutable` (1-year expiry)
- `/*` → SPA fallback to `/index.html`
