# Assessment Agent — Documentation

Complete technical documentation for the **Assessment Agent (Topic 17 Capstone)** application: system design, codebase walkthrough, API & CLI reference, Docker & CI/CD pipeline, testing & verification results, and guardrails/security posture.

## Documentation Index

| Document | Contents |
| --- | --- |
| [PROJECT_DOCUMENT.md](./PROJECT_DOCUMENT.md) | **Complete end-to-end project document** (overview, requirements matrix, planning, architecture, API, model output handling, security, testing, results, limitations, ~300-word reflection, submission checklist) |
| [01-system-design.md](./01-system-design.md) | High-level architecture, Mermaid component/sequence/ER diagrams, trust boundaries, sandbox isolation model |
| [02-codebase-and-implementation.md](./02-codebase-and-implementation.md) | Exact repository layout, module-by-module implementation guide, scoring & reconciliation logic, environment variables |
| [03-api-and-cli-reference.md](./03-api-and-cli-reference.md) | FastAPI REST API endpoints, status/error codes, `python -m app.cli` commands, frontend proxy contract |
| [04-deployment-and-cicd.md](./04-deployment-and-cicd.md) | Local dev setup, Dockerfiles, Nginx config, Docker Compose stack, GitHub Actions CI/CD workflow |
| [05-testing-and-results.md](./05-testing-and-results.md) | Test matrix (26 pytest cases), live execution outputs, real guardrail traces, secret scan, Docker & frontend builds |
| [06-guardrails-security-and-operations.md](./06-guardrails-security-and-operations.md) | Guardrails matrix, failure-mode handling, secret hygiene, MVP limitations, production hardening roadmap |

## Quick Facts

- **Backend**: FastAPI (`0.115.12`), SQLAlchemy (`2.0.38`), Pydantic (`2.10.6`), OpenAI SDK (`1.65.4`), Anthropic SDK (`0.49.0`), PostgreSQL 16 (Compose) / SQLite (local dev)
- **Frontend**: React (`19.0.0`), TypeScript (`5.7.3`), Vite (`6.1.0`), `lucide-react` (`0.468.0`), Nginx (`1.27-alpine` in Docker)
- **Sandbox**: Docker CLI launching hardened ephemeral containers (`--network=none`, `--read-only`, `--cap-drop=ALL`, `--user=65534:65534`)
- **CI/CD**: Single GitHub Actions pipeline at `.github/workflows/ci-cd.yml`
- **Verification**: `26 passed in 3.28s`, frontend `tsc -b && vite build` clean, both Docker images built cleanly, secret scan clean (`0` hits)
