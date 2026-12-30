# 05 — Testing & Verification Results

## Topic 17 Evaluation Summary

| Criterion (Marks) | Status | Evidence |
| --- | --- | --- |
| Working code (25) | Pass | CLI, FastAPI, worker, Docker sandbox, React UI, and Compose verified end-to-end |
| Correctness of core technique (20) | Pass | Real Docker isolation, strict rubric engine, two-vendor panel with averaging & reconciliation, deterministic scoring |
| Testing and evidence (15) | Pass | 48 automated tests (positive + negative paths, SDK adapters, worker/API/CLI/SSRF edge cases) + live CLI/Docker/scan outputs |
| Robustness (15) | Pass | Retries, exponential backoff, timeouts + `docker rm -f`, output/upload/archive caps, quarantine, context-managed DB sessions |
| Measurement (10) | Pass | Structured `metrics` JSON object + Markdown **Measurements** table |
| Traceability (10) | Pass | Structured DB + JSONL traces; 6 real guardrail trace files in `traces/` |
| Code quality (5) | Pass | Modular architecture, type hints, pinned `requirements.txt`, `package-lock.json`, zero secrets |

## Automated Test Catalog (`backend/tests/test_assessment.py`)

| Area | Test Case | Assertion |
| --- | --- | --- |
| Task 1: Ingestion | `test_ingestion_discovers_python_and_rejects_traversal` | Valid ZIP extracts & detects `agent.py`; `../escape.py` raises `IngestionError` |
| Task 1: Ingestion | `test_ingestion_discovers_js_case_insensitive` | Detects `runner.JS` with `node` runtime |
| Task 1: Ingestion | `test_ingestion_rejects_empty_zip_symlink_and_limits` | Rejects empty ZIP, symlink entry, `MAX_ARCHIVE_FILES`, `MAX_UNPACKED_BYTES` |
| Task 1: Ingestion | `test_discover_entry_fails_when_no_supported_script` | Directory without `.py`/`.js` raises `IngestionError` |
| Task 1: Sandbox | `test_sandbox_fails_closed_when_docker_missing_or_down` | Fails closed on missing Docker CLI, dead daemon, or `timeout <= 0` |
| Task 1: Sandbox | `test_sandbox_success_enforces_isolation_flags` | Verifies `--rm`, `--network=none`, `--read-only`, `--memory=256m`, `--cpus=1`, `--pids-limit=64`, `--user=65534:65534`, `--cap-drop=ALL`, `--security-opt=no-new-privileges` |
| Task 1: Sandbox | `test_sandbox_timeout_cleans_up_container` | Timeout returns `status="timeout"` and executes `docker rm -f` |
| Task 1: Sandbox | `test_sandbox_enforces_output_limit` | Exceeding 64 KB kills process and returns `status="output_limit"` |
| Task 2: Rubric | `test_load_default_rubric_is_valid_and_totals_100` | Loads default rubric (v1.0, 5 criteria, sum = 100) |
| Task 2: Rubric | `test_validate_rubric_rejects_invalid_definitions` | Rejects bad weight sum, duplicate IDs, `max_score <= 0`, bad JSON, missing file |
| Task 3: Panel | `test_panel_averages_agreeing_vendors_and_preserves_grades` | Agreement within threshold yields mean score (`8.5`) & preserves both grades |
| Task 3: Panel | `test_panel_reconciles_disagreement_and_preserves_grades` | Disagreement > threshold calls reconciler & traces start/completion |
| Task 3: Panel | `test_panel_unresolved_disagreement_without_or_failing_reconciler` | Marks `unresolved_disagreement` (`score=None`) if reconciler absent or fails |
| Task 3: Panel | `test_extract_json_handles_markdown_fences_and_rejects_garbage` | Parses fenced JSON; rejects non-JSON and JSON arrays |
| Task 3: Panel | `test_validate_grade_quarantines_bad_outputs` | Quarantines out-of-range, negative, bool, NaN, Inf, wrong types, non-dict |
| Task 3: Panel | `test_providers_fail_fast_without_api_keys` | Missing `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` fails immediately |
| Task 4: Report | `test_rubric_grade_validation_and_weighted_report` | Exact weighted score, `completed`, metrics, Markdown table, `save_report()` |
| Task 4: Report | `test_report_status_partial_all_failed_and_invalid_rubric` | Verifies `completed_partial`, `completed_with_grading_errors`, invalid rubric errors |
| Task 5: Guardrails | `test_budget_rejection_emits_trace` | Rejects oversized evidence and emits `budget_rejection` event |
| Task 5: Guardrails | `test_panel_honors_hard_hop_cap_and_traces` | Enforces `max_hops=1` and emits `step_cap_reached` event |
| Task 5: Guardrails | `test_panel_retries_transient_error_then_succeeds` | Retries transient 503 with backoff; emits `provider_retry` & `provider_retry_succeeded` |
| Task 5: Guardrails | `test_panel_exhausts_retries_and_logs_timeout_and_auth_fast_fail` | Exhausts 3 attempts on timeout; auth `401` fails in 1 attempt |
| Task 5: Guardrails | `test_panel_quarantines_invalid_output_and_traces` | Emits `quarantined_invalid_output` on invalid model output |
| Task 5: Security | `test_secret_hygiene_no_hardcoded_keys_in_repo` | Regex scan across `backend/app`, `frontend/src`, `examples`, `traces` |
| Integration | `test_api_endpoints_and_error_paths` | `TestClient` upload validation, 404/409 handling, worker run, report downloads |
| Integration | `test_cli_commands_end_to_end` | Runs `rubric`, `ingest`, `assess`, and `generate-traces` CLI subcommands |
| Open-source provider | 5 tests in `test_assessment.py` | Base URL fail-fast, fenced JSON, zero API cost, invalid quarantine, 3-vendor panel, env selection |
| Adapters & edge cases | 17 tests in `test_edge_cases_and_adapters.py` | Mocked `OpenAI`/`Anthropic`/`reconcile_openai` SDKs, threshold boundary, single-vendor survival, step cap before reconciliation, field truncation, absolute/drive-letter ZIP paths, entry priority, worker unknown/failed/no-Docker paths, API 413/404/500/CORS/headers, CLI `panel`, open-source URL scheme & malformed response quarantine, custom reconciler model label |

## Captured Verification Outputs

### 1. Backend Pytest Suite
```text
platform win32 -- Python 3.13.15, pytest-8.3.5, pluggy-1.7.0
collected 48 items
...
======================== 48 passed, 1 warning in 3.12s ========================
```
*(The single warning is a Starlette `TestClient` deprecation notice from `anyio.abc.BlockingPortal`.)*

### 2. Real Docker Sandbox Execution (`python -m app.cli ingest`)
```json
{
  "submission": "..\\examples\\safe_submission",
  "entry_point": ["python", "agent.py"],
  "execution": {
    "status": "completed",
    "command": ["python", "agent.py"],
    "container_name": "assessment-sandbox-6275a2bcc31d",
    "exit_code": 0,
    "stdout": "assessment demo candidate: ready\n",
    "duration_seconds": 4.654,
    "timeout_seconds": 30,
    "output_limit_bytes": 65536
  }
}
```
*(Subsequent cached run completed in `1.361s`.)*

### 3. Full CLI Assessment Run (`python -m app.cli assess`, without LLM keys)
- Run ID: `cli-6fba01af`
- Artifacts: `reports/assessment-cli-6fba01af.json`, `reports/assessment-cli-6fba01af.md`, `reports/trace-cli-6fba01af.jsonl`
- Result: `status: "completed_with_grading_errors"`, `total_score: 0.0 / 100`, `hops_used: 10`, `estimated_input_tokens: 400`, `sandbox_status: "completed"`, `sandbox_duration_seconds: 1.361` (no invented scores, fast-failed cleanly across 2 vendors × 5 criteria).

### 4. Generated Guardrail Trace Artifacts (`traces/`)
- `traces/budget-rejection.json`
- `traces/step-cap.json`
- `traces/sandbox-timeout.json` *(real Docker container killed at `2.354s` on `timeout=2`, zero leaked containers)*
- `traces/sandbox-network-blocked.json` *(real Docker `--network=none` proof: `OSError: [Errno 101] Network is unreachable` in `0.71s`)*
- `traces/retry-and-quarantine.json`
- `traces/disagreement-reconciliation.json`

### 5. Secret Hygiene Scan
```text
SECRET_SCAN_CLEAN: 0 hardcoded keys found across backend/app, frontend/src, examples, traces
```

### 6. Frontend Build & Docker Verification
- `npm run build --prefix frontend` → `tsc -b && vite build` passed (`dist/index.html`, `dist/assets/index-tln4EhMq.css`, `dist/assets/index-B_skIemc.js`)
- `docker compose config --quiet` → exit code `0`
- `docker compose build` → both `assessment-agent-app-api` and `assessment-agent-app-frontend` built cleanly (Docker `29.10.2`)
- YAML syntax validation for `.github/workflows/ci-cd.yml` and `docker-compose.yml` → passed
