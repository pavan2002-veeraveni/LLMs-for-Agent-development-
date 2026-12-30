# 06 — Guardrails, Security & Operations

## Required Guardrails Matrix (Topic 17)

| Control | Implementation | Where Enforced | Trace Event / Evidence |
| --- | --- | --- | --- |
| Step limit | Hard cap (`STEP_CAP=30`) on loop iterations & API hops | `grading.py`, `worker.py`, `cli.py` | `step_cap_reached` (`traces/step-cap.json`) |
| Timeout | 25s per provider call; configurable sandbox timeout (default 60s) + `docker rm -f` cleanup | `grading.py`, `sandbox.py` | `provider_timeout`, `sandbox_finished` (`status: "timeout"`, `traces/sandbox-timeout.json`) |
| Retry | Bounded exponential backoff (`0.25s`, `0.5s`), max 3 attempts on transient errors only | `grading.py` | `provider_retry`, `provider_retry_succeeded`, `provider_retry_exhausted` (`traces/retry-and-quarantine.json`) |
| Token budget | Conservative ~4 chars/token estimate; rejects inputs above `TOKEN_BUDGET=12000` before calling provider | `grading.py` (`estimate_tokens()`) | `budget_rejection` (`traces/budget-rejection.json`) |
| Output validation | Fenced-JSON extraction + strict schema/type/finite/bounds checks; truncates rationale/evidence/remediation | `grading.py` (`validate_grade()`) | `quarantined_invalid_output` (`traces/retry-and-quarantine.json`) |
| Secret hygiene | API keys loaded exclusively via `os.getenv()`; `.env*` gitignored & dockerignored | `config.py`, `grading.py`, `.gitignore`, `.dockerignore` | `test_secret_hygiene_no_hardcoded_keys_in_repo` + PowerShell scan (`0` hits) |
| No-network sandbox | `--network=none`, `--read-only`, `--cap-drop=ALL`, `--user=65534:65534`, `--security-opt=no-new-privileges`, 64 KB output cap | `sandbox.py` | `sandbox_finished` + unit test asserting every flag |

## Failure Mode Handling

| Failure Scenario | Expected Behavior |
| --- | --- |
| Missing/malicious ZIP (`../`, symlink, empty, bomb) | HTTP `400`, partial extraction deleted, archive deleted |
| Upload > 20 MB | HTTP `413` (Nginx allows up to `25m` so multipart overhead passes to FastAPI) |
| Blank assessment name or non-`.zip` file | HTTP `400` |
| Docker CLI or daemon unavailable | Fail closed (`SandboxUnavailable`), recorded in trace & report (`sandbox_status: "sandbox_unavailable"`) |
| Candidate script hangs or floods stdout/stderr | Killed, `docker rm -f <container>`, recorded as `timeout` or `output_limit` |
| Provider keys missing or HTTP `401`/`403` | Fails fast in 1 hop (no retries), never invents scores |
| Transient provider error (e.g. `503`, timeout) | Up to 3 attempts with exponential backoff (`0.25s`, `0.5s`) |
| Invalid/out-of-bounds model JSON | Quarantined, logged as `quarantined_invalid_output` |
| Vendors disagree > 20% | Invokes `reconcile_openai()`; if absent/fails, marks `unresolved_disagreement` (`score: null`) |
| Report requested before completion | HTTP `409 Conflict` |
| Unknown run ID or report format | HTTP `404 Not Found` |

## Known MVP Limitations & Production Hardening Roadmap

1. **Docker socket exposure**: Compose mounts `/var/run/docker.sock` into `api` (running as root inside the container). For public deployments, decouple execution onto a dedicated isolated sandbox worker host (e.g., gVisor, Firecracker, or Kubernetes Jobs) with no host socket mounted in the API container.
2. **Authentication & RBAC**: Currently intended for trusted operator environments. Add OIDC/JWT auth, per-tenant ownership checks, and rate limiting before exposing publicly.
3. **Database migrations**: Startup uses SQLAlchemy `Base.metadata.create_all(engine)`. Introduce Alembic migrations for versioned schema evolution in production.
4. **Background job queue**: Runs spawn via `subprocess.Popen`. Replace with a durable queue (Redis/Celery, RQ, or Temporal) with dead-letter handling and concurrency limits.
5. **Exact billing & token accounting**: Cost/token metrics currently use a conservative character-to-token estimate (`~4 chars/token`). Replace with provider response `usage` metadata when running live against OpenAI/Anthropic.
6. **Malware scanning & retention**: Add ClamAV/static scanning on extracted ZIPs and automated TTL cleanup for `submissions/`, `reports/`, and `traces/`.
