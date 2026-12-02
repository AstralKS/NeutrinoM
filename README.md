# Neutrino - AI Development Advisor

> AI Repository Intelligence Platform — full-stack GitHub analyzer with parallel LLM agents, RAG, and AWS EC2 CI/CD.

**Live Demo:** [https://neutrino-m1.vercel.app/](https://neutrino-m1.vercel.app/) · [Guest `/demo`](https://neutrino-m1.vercel.app/demo)

## Demo

![Neutrino Demo](./docs/demo.gif)

Explore pre-analyzed repositories without signing in at [`/demo`](/demo) (powered by static JSON fixtures in `backend/src/advisor/demo/samples/` — zero LLM, GitHub, or database calls).

To export a real analysis from Supabase into a sanitized demo fixture:
```bash
cd backend
python scripts/export_sample.py <analysis_id> <slug>
```

---

## Overview

The **AI Development Advisor** is a full-stack system that analyzes GitHub repositories to provide:
- **Technical Summaries** for engineers (architecture, code quality, security, roadmap)
- **Executive Summaries** for business leaders (risks, opportunities, action plans)
- **Trend Intelligence** — version-aware market data enriched via RAG (Supabase pgvector)

### Tech Stack
- **Backend**: Python 3.12+, FastAPI, Uvicorn, Supabase (SQL + pgvector), OpenRouter (LLM)
- **Frontend**: React 19, TypeScript, Vite, Tailwind CSS 4, Framer Motion, Nginx (production)
- **Legacy/Admin-UI**: Streamlit

---

## Quick Start

### 1. Backend Setup

```bash
cd backend

# Install dependencies (using uv is recommended)
uv sync
# OR with pip
pip install -r requirements.txt

# Copy .env.example to .env at the repo root and fill in real values
# Start API server
uv run uvicorn advisor.api.endpoints:app --reload --port 8000
```

### 2. Frontend Setup

```bash
cd frontend

# Install dependencies
npm install

# Start Development Server
npm run dev
```

**Access:**
- **Web App**: http://localhost:5173
- **Guest Demo**: http://localhost:5173/demo
- **API**: http://localhost:8000
- **API Docs**: http://localhost:8000/docs

---

## Architecture & Deployment

- **Containerization (`backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`)**:
  - Multi-stage non-root `python:3.12-slim` backend image running `uvicorn advisor.api.endpoints:app --host 0.0.0.0 --port 8000 --workers 1` with a `600M` memory limit in `docker-compose.yml` (tailored for AWS Free Tier EC2 `t2.micro` / `t3.micro` 1 GB RAM).
  - Multi-stage non-root `node:20-alpine` → `nginx:alpine` frontend image serving the SPA on port `8080` (mapped to `80` in `docker-compose.yml`) with a `150M` memory limit.
  - Both containers define `HEALTHCHECK` probes against `/health`.
  - `TODO(owner)`: document EC2 host swap configuration and EBS volume sizing.
- **Database Migrations (`backend/migrations/`)**:
  - SQL migrations for `analysis_records` and RLS policies (`001_create_analysis_records.sql`, `002_add_trend_version_columns.sql`, `migration_add_missing_columns.sql`, `migration_auth_rls.sql`).
- **CI/CD (`.github/workflows/ci-cd.yml`)**:
  - **CI (`test-and-build`)**: Runs on PRs and pushes to `main` — Ruff linting, backend unit tests (`pytest`), frontend ESLint, Vite production build, and Docker Buildx build verification for both images.
  - **CD (`deploy`)**: Runs on pushes to `main` after CI passes — builds and pushes images to Docker Hub via `docker/build-push-action@v5`, copies `docker-compose.yml` via `appleboy/scp-action`, and restarts services on the target host via `appleboy/ssh-action` (`docker compose pull && docker compose up -d --remove-orphans`).

---

## Security & Privacy

- **Authentication**: Live analysis (`POST /analyze`) and user history (`GET /user/history`) require a Supabase JWT verified via JWKS (`ES256`/`RS256`/`PS256`) or `SUPABASE_JWT_SECRET` (`HS256`).
- **Ephemeral GitHub Tokens**: Private repository access tokens (`github_token` / `access_token` on `POST /analyze`, or `X-GitHub-Token` on `GET /user/github/repos`) are passed in memory to the GitHub client for the duration of the request and are never written to `AnalysisRecord` or persisted to Supabase.
- **Cost Protection (Daily Quotas)**: `POST /analyze` enforces rolling 24-hour limits per authenticated user (`MAX_ANALYSES_PER_USER_PER_DAY`, default `5`) and globally (`MAX_ANALYSES_GLOBAL_PER_DAY`, default `50`), returning HTTP `429` when exceeded.
- **Guest Demo Isolation**: `GET /demo/samples` and `GET /demo/samples/{slug}` serve static validated JSON fixtures with no LLM, GitHub, or database calls.

---

## Performance

| Repository Size | Measured Median Duration |
|---|---|
| Small | `TODO(owner): measured median` |
| Medium | `TODO(owner): measured median` |
| Large | `TODO(owner): measured median` |

---

## Configuration

Copy `.env.example` to `.env` at the repository root. Key variables:

| Variable | Description |
|---|---|
| `SUPABASE_URL` | Your Supabase Project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | Supabase Service Role Key (backend only) |
| `SUPABASE_JWT_SECRET` | Supabase JWT secret for HS256 token verification |
| `OPENROUTER_API_KEY_1` | Primary OpenRouter LLM API key (optional `2..4` for rotation) |
| `GITHUB_TOKEN` | GitHub PAT (recommended — raises API rate limit) |
| `SERPER_API_KEY` | Optional Serper API key for trend web search |
| `ALLOWED_ORIGINS` | Comma-separated allowed CORS origins |
| `MAX_ANALYSES_PER_USER_PER_DAY` | Rolling 24h per-user limit for `POST /analyze` (default `5`) |
| `MAX_ANALYSES_GLOBAL_PER_DAY` | Rolling 24h global limit for `POST /analyze` (default `50`) |
| `VITE_SUPABASE_URL` | Frontend Supabase URL |
| `VITE_SUPABASE_ANON_KEY` | Frontend Supabase anon/public key |
| `VITE_API_URL` | Backend API base URL for the frontend |

---

## Development

### Backend Commands
```bash
# Linting
ruff check --ignore E501 backend/src/

# Unit Tests
pytest backend/tests/test_parser.py backend/tests/test_recommendations.py backend/tests/test_risks.py backend/tests/test_architecture.py backend/tests/test_demo.py backend/tests/test_rate_limit.py -v
```

### Frontend Commands
```bash
cd frontend
npm run lint
npm run build
```

---

## HTTPS with Caddy

To serve Neutrino over HTTPS with automatic Let's Encrypt certificates:

1. Point your domain's `A` record to your server's public IP and ensure ports `80` and `443` are open.
2. Set `DOMAIN=your-domain.com` in `.env` (and include `https://your-domain.com` in `ALLOWED_ORIGINS`).
3. Start the stack with the Caddy override file:

```bash
docker compose -f docker-compose.yml -f docker-compose.https.yml up -d
```

Caddy terminates TLS on port `443`, persists certificates in the `caddy_data` and `caddy_config` Docker volumes, and proxies traffic to `frontend:8080`.

---

## License

MIT
