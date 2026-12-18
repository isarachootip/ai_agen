# Production Deployment Guide (Railway & Fly.io)

This guide covers deploying **Thai AI Chat Agent SaaS** (`backend`, `worker`, `dashboard`) with managed **PostgreSQL 16 + pgvector**, **Redis**, **S3/Cloudflare R2**, **Supabase Auth**, **Omise**, and **Sentry**.

---

## 1. Architecture Overview

| Service | Source / Dockerfile | Role |
|---|---|---|
| `backend` | `backend/Dockerfile` (`target: production`) | FastAPI REST API + LINE/Omise webhooks (`:8000`) |
| `worker` | `backend/Dockerfile` (`target: production`, cmd `arq app.workers.settings.WorkerSettings`) | Document ingest, LINE inbound replies, auto-return, billing & PDPA crons |
| `dashboard` | `dashboard/Dockerfile` | Next.js 15 Thai Shop Dashboard (`:3000`) |
| PostgreSQL 16 + pgvector | Supabase / Neon / Railway Postgres | Primary DB with `FORCE ROW LEVEL SECURITY` on `app_user` |
| Redis | Upstash / Railway Redis | ARQ job queue, 2.5s burst debounce, rate limiter |
| Object Storage | Cloudflare R2 / AWS S3 | Uploaded knowledge-base files + daily DB backups |

---

## 2. Database Preparation (Mandatory RLS Setup)

1. Provision PostgreSQL 16 with `pgvector` enabled (`CREATE EXTENSION IF NOT EXISTS vector;`).
2. Create a non-superuser role `app_user` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) with a strong password (`APP_DB_PASSWORD`).
3. Set **two** database URLs:
   - `DATABASE_MIGRATION_URL`: table owner / superuser connection (used **only** by `alembic upgrade head`).
   - `DATABASE_URL`: `app_user` connection (used by `backend` and `worker` so PostgreSQL `FORCE ROW LEVEL SECURITY` can never be bypassed).
4. Run migrations once (or automatically on `backend` startup):
   ```bash
   alembic upgrade head
   ```

---

## 3. Required Production Environment Variables

### Backend & Worker
- `APP_ENV=production`
- `DATABASE_URL`, `DATABASE_MIGRATION_URL`, `APP_DB_PASSWORD`
- `REDIS_URL`
- `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`
- `LLM_PROVIDER=gemini` (or `anthropic`), `GEMINI_API_KEY` (or `ANTHROPIC_API_KEY`), `LLM_DEFAULT_MODEL=gemini-3.5-flash-lite`
- `EMBEDDING_PROVIDER=gemini`, `EMBEDDING_MODEL=gemini-embedding-001`, `EMBEDDING_DIMENSIONS=1024`
- `FERNET_KEY` (generate via `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
- `SUPABASE_URL`, `SUPABASE_JWKS_URL` (e.g. `https://<project>.supabase.co/auth/v1/.well-known/jwks.json`)
- `PUBLIC_API_BASE_URL=https://api.yourdomain.com`
- `CORS_ORIGINS=https://app.yourdomain.com` (**never** `*`)
- `OMISE_PUBLIC_KEY`, `OMISE_SECRET_KEY`, `OMISE_WEBHOOK_SECRET`
- `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE=0.1`
- `RATE_LIMIT_TENANT_PER_MINUTE=120`, `RATE_LIMIT_CUSTOMER_PER_MINUTE=20`

### Dashboard
- Build arg & runtime env: `NEXT_PUBLIC_API_URL=https://api.yourdomain.com`

---

## 4. Deploy on Railway

1. Create a new Railway project and link your GitHub repository.
2. Add Managed **PostgreSQL** (pgvector template) and **Redis** services.
3. Add 3 services from the repo:
   - **backend**: Root Directory `backend`, Dockerfile Path `Dockerfile`, Build Target `production`, Healthcheck Path `/health`, Domain `api.yourdomain.com`.
   - **worker**: Root Directory `backend`, Dockerfile Path `Dockerfile`, Build Target `production`, Start Command `arq app.workers.settings.WorkerSettings`.
   - **dashboard**: Root Directory `dashboard`, Dockerfile Path `Dockerfile`, Build Arg `NEXT_PUBLIC_API_URL=https://api.yourdomain.com`, Domain `app.yourdomain.com`.
4. Add a **Railway Cron** service (`0 3 * * *`) running `scripts/backup_postgres.sh` with `BACKUP_DATABASE_URL` and `BACKUP_S3_BUCKET`.

---

## 5. Deploy on Fly.io

1. Choose `sin` (Singapore) region for lowest latency to Thailand (`~30ms`).
2. Deploy each app with its own `fly.toml`:
   ```bash
   # Backend API
   fly launch --name shopai-api --region sin --dockerfile backend/Dockerfile --build-target production
   fly secrets set APP_ENV=production FERNET_KEY=... DATABASE_URL=... REDIS_URL=...

   # ARQ Worker (no public HTTP port)
   fly launch --name shopai-worker --region sin --dockerfile backend/Dockerfile --build-target production --no-public-ips
   # In worker fly.toml: [processes] app = "arq app.workers.settings.WorkerSettings"

   # Next.js Dashboard
   fly launch --name shopai-dashboard --region sin --dockerfile dashboard/Dockerfile \
     --build-arg NEXT_PUBLIC_API_URL=https://api.yourdomain.com
   ```

---

## 6. Automated Daily Backups & Restore Verification

- `scripts/backup_postgres.sh` dumps the database (`pg_dump | gzip -9`), uploads encrypted (`AES256`) to S3/R2, and prunes archives older than `BACKUP_RETENTION_DAYS` (default 30 days).
- Test restore monthly into a staging database:
  ```bash
  gunzip -c chatbot_YYYYMMDDTHHMMSSZ.sql.gz | psql "$STAGING_DATABASE_MIGRATION_URL"
  ```

---

## 7. Super-Admin Promotion

Promote your operator account once in production Postgres:
```sql
UPDATE users SET is_super_admin = true WHERE email = 'founder@yourdomain.com';
```
Then visit `https://app.yourdomain.com/admin` to monitor all tenants, message volume, estimated LLM cost, and Omise paid revenue.

---

## 8. Deploy on a Linux VPS (Ubuntu + Docker Compose + Caddy Auto-HTTPS)

Recommended minimum VPS spec: **2 vCPU / 4 GB RAM / 40 GB SSD** (4 vCPU / 8 GB RAM for concurrent live voice calls).

### Option A: Coolify on VPS (Single Domain via `gateway`)
1. Connect your GitHub repository (`https://github.com/isarachootip/ai_agen`) in Coolify using **Docker Compose** (`docker-compose.yml`).
2. Attach **one** domain to the **`gateway`** service (port `80`):
   - `https://tamdiagent.tamadee.online` -> routes `/` to `dashboard:3000` and `/api/*` (stripped) to `backend:8000` with full WebSocket (`wss://`) support.
   - Leave Domain blank on `backend` and `dashboard`.
3. Set Environment Variables in Coolify (mark `NEXT_PUBLIC_API_URL` as **Build Variable** as well!):
   ```env
   PUBLIC_API_BASE_URL=https://tamdiagent.tamadee.online/api
   NEXT_PUBLIC_API_URL=https://tamdiagent.tamadee.online/api
   API_ROOT_PATH=/api
   CORS_ORIGINS=https://tamdiagent.tamadee.online
   ```
   Plus `FERNET_KEY`, `GEMINI_API_KEY`, strong DB/MinIO passwords, and `JWT_SECRET` (generate via `python -c "import secrets; print(secrets.token_urlsafe(48))"`) for built-in Email + Password login in `APP_ENV=production` without Supabase (or `SUPABASE_JWKS_URL` if using Supabase Auth).
4. Click **Deploy** and verify `https://tamdiagent.tamadee.online/api/health` and `https://tamdiagent.tamadee.online`.

### Option B: Bare Ubuntu VPS with Caddy (`docker-compose.vps.yml`)
1. Point DNS `A` records for `app.yourdomain.com` and `api.yourdomain.com` to your VPS IPv4 address, and allow TCP ports `22`, `80`, `443` in `ufw`.
2. SSH into the VPS, install Docker + Compose plugin, and clone the repo:
   ```bash
   git clone https://github.com/isarachootip/ai_agen.git
   cd ai_agen
   cp .env.example .env
   ```
3. Edit `.env` with your production domains, strong passwords, `FERNET_KEY`, `GEMINI_API_KEY`, `SUPABASE_JWKS_URL`, and:
   ```env
   APP_ENV=production
   APP_DOMAIN=app.yourdomain.com
   API_DOMAIN=api.yourdomain.com
   PUBLIC_API_BASE_URL=https://api.yourdomain.com
   NEXT_PUBLIC_API_URL=https://api.yourdomain.com
   CORS_ORIGINS=https://app.yourdomain.com
   ```
4. Launch the full stack with automatic Let's Encrypt HTTPS + WebSocket (`wss://`) routing:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d --build
   ```
5. Verify health and live logs:
   ```bash
   curl -fsS https://api.yourdomain.com/health
   docker compose -f docker-compose.yml -f docker-compose.vps.yml ps
   ```
6. To update after future pushes:
   ```bash
   git pull origin main
   docker compose -f docker-compose.yml -f docker-compose.vps.yml up -d --build
   ```
