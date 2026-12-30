# 04 — Deployment & CI/CD

## Local Development (Windows PowerShell)

```powershell
# Backend
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend (second terminal)
cd frontend
npm install
npm run dev
```

Copy `.env.example` to `.env` (or export variables in your shell) to supply `OPENAI_API_KEY` and `ANTHROPIC_API_KEY`. Local development defaults to SQLite at `data/assessment.db`.

## Docker Architecture

### Backend Image (`backend/Dockerfile`)
- **Stage 1 (`builder`)**: `python:3.11-slim`, creates `/opt/venv`, installs pinned dependencies from `requirements.txt` with `PIP_NO_CACHE_DIR=1`.
- **Stage 2 (`runtime`)**: `python:3.11-slim`, installs `docker.io` CLI (required by `app/sandbox.py`), creates `/data/{submissions,reports,traces}`, copies `/opt/venv` and `app/`, exposes `8000`, defines `HEALTHCHECK` against `http://127.0.0.1:8000/api/health`, runs `uvicorn app.main:app --host 0.0.0.0 --port 8000`.

### Frontend Image (`frontend/Dockerfile`)
- **Stage 1 (`build`)**: `node:20-alpine`, copies `package.json` and `package-lock.json*`, runs `npm ci` when lockfile exists, sets `VITE_API_URL` (default `""` for same-origin `/api/*`), executes `npm run build` (`tsc -b && vite build`).
- **Stage 2 (`runtime`)**: `nginx:1.27-alpine`, installs `frontend/nginx.conf`, copies `dist/` to `/usr/share/nginx/html`, exposes `80`, defines `HEALTHCHECK` against `http://127.0.0.1/healthz`.

### Docker Compose Stack (`docker-compose.yml`)

```sh
docker compose up -d --build
```

| Service | Image / Build | Port | Healthcheck | Depends On |
| --- | --- | --- | --- | --- |
| `db` | `postgres:16-alpine` | internal `5432` | `pg_isready` | — |
| `api` | `./backend/Dockerfile` | `8000:8000` | `GET /api/health` | `db` (`service_healthy`) |
| `frontend` | `./frontend/Dockerfile` | `5173:80` | `GET /healthz` | `api` (`service_healthy`) |

Named volumes: `assessment-db` (`/var/lib/postgresql/data`) and `assessment-data` (`/data`).

## CI/CD Pipeline (`.github/workflows/ci-cd.yml`)

Single unified GitHub Actions workflow triggered on `push` to `main`, `pull_request` to `main`, and `workflow_dispatch`.

```mermaid
flowchart LR
    A["backend-test\nPython 3.11 + Postgres 16\n• pip install\n• rubric schema check\n• pytest -v\n• FastAPI + PG16 schema init"] --> C["docker-smoke-test\n• docker compose config\n• up -d --build --wait\n• curl /api/health, /api/rubrics\n• curl /healthz, /, proxied /api/health\n• down -v"]
    B["frontend-build\nNode 20\n• npm ci\n• tsc --noEmit\n• npm run build\n• verify dist/index.html"] --> C
    C -->|"push to main only"| D["publish-images\nGHCR Matrix (backend, frontend)\n• Buildx + GHA cache\n• tags: sha-<short>, latest"]
```

### Pipeline Security & Reliability Practices
- `concurrency` cancels superseded runs per branch/PR.
- Minimal permissions (`contents: read` globally; `packages: write` scoped only to `publish-images`).
- Smoke tests run without external LLM secrets (provider keys default to empty string).
- Logs are automatically dumped if `docker-smoke-test` fails, and Compose resources are always torn down (`if: always()`).
- Published GHCR images: `ghcr.io/<owner>/<repo>-backend` and `ghcr.io/<owner>/<repo>-frontend`.
