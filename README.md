# Thai AI Chat Agent SaaS

Multi-tenant AI Chat Agent SaaS for Thai online shops (LINE OA first) grounded strictly in each shop's uploaded knowledge base, with PostgreSQL Row Level Security (RLS), hybrid vector + keyword retrieval, human handoff, and Omise billing.

## Architecture (Phase 1–3)

- **Backend**: Python 3.12, FastAPI, SQLAlchemy 2.x (async), Alembic, Pydantic v2, structlog
- **Database**: PostgreSQL 16 + `pgvector` (`vector(1024)` + HNSW cosine index + GIN `tsvector` index)
- **Tenant Isolation**: Every tenant-owned table enforces `FORCE ROW LEVEL SECURITY` using non-superuser role `app_user` (`NOBYPASSRLS`) keyed on transaction-local `app.tenant_id`
- **RAG Core**:
  - Parsing: PyMuPDF (text PDF), python-docx (DOCX), pandas/openpyxl (XLSX/CSV preserving atomic rows), TXT
  - Thai NLP & Chunking: PyThaiNLP sentence/word segmentation (~500 tokens, ~50 overlap, zero mid-word splits)
  - Embeddings: pluggable 1024-dim interface (Google Gemini `gemini-embedding-001`, `BAAI/bge-m3` via optional `[local-embeddings]`, OpenAI `text-embedding-3-small`, deterministic `mock`)
  - Hybrid Retrieval: pgvector cosine (top 20) + PyThaiNLP `tsvector` keyword search (top 20) merged via Reciprocal Rank Fusion (top 6), tenant-filtered + RLS-enforced
  - Generation: Thai system prompt, untrusted XML delimiting, last 10 messages of history, pluggable Google Gemini (structured JSON schema) & Anthropic Claude (forced tool use `respond_to_customer`) for structured handoff + source citations
- **Channels (Phase 3)**: LINE Messaging API (`POST /webhooks/line/{channel_id}`) with HMAC-SHA256 signature verification, `webhook_events` deduplication, Fernet-encrypted credentials, 2.5s Redis text burst debouncing, loading indicator, reply-to-push fallback, image/slip handoff, sticker fallback, and trial/quota enforcement
- **Queue**: Redis 7 + ARQ worker (`ingest_document_job`, `process_line_event_job`)
- **Object Storage**: S3-compatible MinIO (local dev)

## Quick Start (Docker Compose)

1. Copy the example environment file:
   ```bash
   cp .env.example .env
   ```
2. Start all services (`postgres`, `redis`, `minio`, `backend`, `worker`):
   ```bash
   docker compose up -d --build
   ```
3. Run database migrations:
   ```bash
   docker compose exec backend alembic upgrade head
   ```
4. Verify API health:
   ```bash
   curl http://localhost:8000/health
   ```
   - PostgreSQL (`pgvector`) is exposed on host port `5439` by default (`POSTGRES_HOST_PORT`).
   - Redis is exposed on host port `6380` by default (`REDIS_HOST_PORT`).
   - MinIO Console is available at `http://localhost:9001`.

## Deployment Notes (Coolify)

- `docker-compose.yml` uses `expose:` (no hardcoded host `ports:`) and bakes PostgreSQL init scripts into `infra/postgres/Dockerfile`, so Coolify deploys with `-f docker-compose.yml` without port collisions (`8000`, `9000`, `5432`, `6379`).
- Point Coolify's Domain for the `backend` service to port `8000`.
- Local development automatically merges `docker-compose.override.yml` to expose localhost ports and mount `./backend:/app` for hot reload.

## Running Tests & Quality Checks

Run static analysis, strict type checking, and the full test suite (including PostgreSQL RLS cross-tenant isolation tests):

```bash
docker compose exec backend ruff check .
docker compose exec backend mypy app tests evals
docker compose exec backend pytest -v
```

## Phase 2 RAG CLI & Evaluation Suite

Ingest a document and ask grounded Thai questions directly via CLI:

```bash
# 1. Ingest a knowledge base document (uploads to MinIO -> parses -> chunks -> embeds -> indexes)
docker compose exec backend python -m app.cli ingest \
  --tenant 11111111-1111-1111-1111-111111111111 \
  --create-tenant "สยามสไตล์" \
  --file evals/fixtures/sample_thai_shop_policy.txt \
  --embedding-provider mock

# 2. Ask a grounded Thai question (omit --mock-llm when ANTHROPIC_API_KEY is set)
docker compose exec backend python -m app.cli ask \
  --tenant 11111111-1111-1111-1111-111111111111 \
  --embedding-provider mock \
  --mock-llm \
  "ค่าจัดส่งกี่บาท ส่งฟรีครบเท่าไหร่คะ"
```

Run the 20-case Thai e-commerce RAG evaluation suite:

```bash
# Auto mode uses live Claude when ANTHROPIC_API_KEY is set, otherwise runs offline mock mode
docker compose exec backend python -m evals.runner
```

> To enable local `BAAI/bge-m3` embeddings on a machine with PyTorch support, install the optional extra: `pip install -e ".[local-embeddings]"`.

## Phase 3 LINE OA Setup & Local Testing (`ngrok`)

1. **Create a LINE Messaging API Channel**
   - Go to [LINE Developers Console](https://developers.line.biz/console/) and create (or select) a Provider.
   - Create a new **Messaging API** channel for your shop.
   - Under **Basic settings**, copy the **Channel secret** (`webhook_secret`).
   - Under **Messaging API**, issue and copy a **Channel access token (long-lived)**.
   - Disable LINE's built-in **Auto-reply messages** in LINE Official Account Manager so only your AI bot replies.

2. **Generate a Fernet Key for Encrypted Credentials**
   ```bash
   docker compose exec backend python -c "from app.core.crypto import generate_fernet_key; print(generate_fernet_key())"
   ```
   Put the output into `FERNET_KEY=...` in your `.env` and restart `backend` and `worker`.

3. **Expose Local Backend via `ngrok`**
   ```bash
   ngrok http 8000
   ```
   Copy the HTTPS forwarding URL (e.g. `https://<subdomain>.ngrok-free.app`).

4. **Configure the Webhook URL in LINE Developers Console**
   - Set **Webhook URL** to:
     ```text
     https://<subdomain>.ngrok-free.app/webhooks/line/<channel_id>
     ```
   - Enable **Use webhook** and click **Verify** (LINE sends an empty signed `events: []` request and expects `200 OK`).
   - Send a message from your personal LINE app to the OA — the webhook validates `X-Line-Signature`, dedupes by `webhookEventId`, debounces rapid bursts (2.5s), runs the RAG pipeline in ARQ, and replies directly in LINE.

## Shop Dashboard (Phase 5 — Next.js 15 Thai UI)

Run the full stack (`postgres`, `redis`, `minio`, `backend`, `worker`, `dashboard`):

```bash
docker compose up -d --build
```

- **Dashboard UI**: `http://localhost:3000` (Thai UI, 7-day free trial signup at `/signup`, 3-step `/onboarding`, `/knowledge`, `/channels`, `/playground`, `/inbox`, `/settings/bot`, `/analytics`, `/team`, `/billing`)
- **Backend API**: `http://localhost:8000` (`http://localhost:8000/docs` OpenAPI)
- In local `development` mode (without `SUPABASE_JWKS_URL`), `/signup` and `/login` automatically issue Dev JWT tokens so you can test the entire dashboard immediately.

### Playwright E2E Smoke Test (`signup -> upload -> playground answer`)

```bash
cd dashboard
npx playwright install chromium
npm run test:e2e
```

## Security, PDPA, Observability & Production Deploy (Phase 7)

- **Prompt-Injection Eval Suite**: `docker compose exec backend python -m evals.injection_runner --mode mock` (or `--mode live`)
- **PDPA Console & Legal Drafts**: `/settings/pdpa`, `/legal/privacy`, `/legal/terms` (drafts marked for legal counsel review)
- **Super-Admin Console**: `/admin` (tenants, usage, LLM cost vs Omise revenue — requires `users.is_super_admin = true`)
- **Automated PostgreSQL Backups**: `scripts/backup_postgres.sh`
- **Production Deployment Guide (Railway & Fly.io)**: see [docs/DEPLOY.md](docs/DEPLOY.md)
- **CI Pipeline**: `.github/workflows/ci.yml` (Ruff, Mypy strict, Pytest, Prompt-Injection + RAG Evals, Next.js Typecheck/Lint/Build/Audit)

## Multi-Channel Setup Guides (Phase 8 — Facebook, Instagram, Web Widget)

### Facebook Messenger & Instagram DM
1. Create a **Meta Developer App** (Business type) and add **Messenger** and/or **Instagram** products.
2. Link your Facebook Page (and connected Instagram Professional Account) and generate a **Page Access Token** (`pages_messaging`, `instagram_manage_messages`).
3. In the Dashboard (`/channels`), select **Facebook Messenger** or **Instagram DM**, enter the **Page Access Token**, **Meta App Secret** (used to verify `X-Hub-Signature-256`), and a **Verify Token**.
4. Copy the generated **Webhook URL** (`/webhooks/facebook/{channel_id}` or `/webhooks/instagram/{channel_id}`) into Meta Developer Console -> Webhooks -> Callback URL, enter the same **Verify Token**, and subscribe to `messages`.

### Embeddable Web Chat Widget
1. In the Dashboard (`/channels`), select **Web Chat Widget**, optionally restrict `allowed_origins` (e.g. `https://myshop.com`), and pick your brand accent color.
2. Copy the generated `<script>` snippet and paste it before `</body>` on your website:
   ```html
   <script src="https://api.yourdomain.com/widget/<channel_id>/embed.js" async></script>
   ```
3. Customer chats run through the exact same RAG, quota, and handoff pipeline, and human agent replies from `/inbox` appear automatically inside the visitor's chat bubble.

## Voicebot Phase 1 — Voice Note Support (LINE, Meta, Web Widget)

- **Pluggable STT & TTS**: Configured via `STT_PROVIDER` / `TTS_PROVIDER` (`gemini` default using `GEMINI_API_KEY`, `openai`, or `mock` for offline tests), `STT_MODEL`, and `TTS_MODEL`.
- **Supported Channels**:
  - **LINE OA**: Downloads inbound audio from `api-data.line.me`, transcribes via STT, runs Handoff + RAG, and replies with text (+ audio message when `voice_reply_enabled=true` in `/settings/bot`).
  - **Facebook Messenger & Instagram DM**: Downloads inbound audio from allowlisted Meta CDN hosts (SSRF-guarded), transcribes, and replies with text (+ optional audio attachment).
  - **Web Chat Widget**: Includes a microphone button (`MediaRecorder`) uploading to `POST /widget/{channel_id}/voice` and inline `<audio controls>` playback in chat bubbles and Dashboard `/inbox`.
- **Signed Audio Streaming**: Outbound/inbound voice clips are stored under `voice/{tenant_id}/{conversation_id}/...` in S3/MinIO and streamed via time-limited HMAC-signed tokens at `GET /media/voice/{token}` (with automatic text-only fallback if TTS or channel audio delivery fails).

## Voicebot Phase 2 — Real-time Web Voicebot (Gemini Live API + WebSocket)

- **Pluggable Live Voice Engine**: Configured via `VOICE_LIVE_PROVIDER` (`gemini` using `google-genai` Live API or `mock` for offline dev/tests), `VOICE_LIVE_MODEL`, and `VOICE_LIVE_MAX_SESSION_SECONDS` (default `300`).
- **Grounded Voice Tools under `FORCE RLS`**: Live voice sessions expose `search_shop_knowledge` (Thai hybrid `pgvector` + `tsvector` RRF retrieval) and `handoff_to_human` (`execute_handoff` -> Inbox + LINE alert) directly as real-time function tools.
- **Full-Duplex WebSocket Endpoints**:
  - **Public Web Widget**: `WS /widget/{channel_id}/live?visitor_id=...` (16kHz PCM16 in / 24kHz PCM16 out, barge-in `interrupted`, live captions, persisted to `messages` and `voice_sessions`). Enable per shop via `realtime_voice_enabled` in `/settings/bot`.
  - **Dashboard Live Voice Playground**: `WS /playground/live?token=<jwt>` available directly inside `/playground` ("โทรคุยเสียงสด" tab) and call logs at `GET /voice/sessions`.

## Voicebot Phase 3 — Phone / SIP Call Center Voicebot (Twilio Media Streams)

1. In the Dashboard (`/channels`), select **Phone / SIP (Twilio)**, enter your shop's **Phone Number** (`+66...`), **Twilio Auth Token**, optional **Twilio Account SID**, and optional **Handoff Transfer Phone Number** (`+66...` for live `<Dial>` transfer when human handoff triggers).
2. Copy the generated **Voice Webhook URL** (`/webhooks/phone/{channel_id}`) into Twilio Phone Number -> Voice Configuration -> "A call comes in" (HTTP POST) or your Twilio Elastic SIP Trunk / PBX webhook.
3. Inbound calls are verified via `X-Twilio-Signature`, bridged over `WS /webhooks/phone/{channel_id}/stream` using a pure-Python G.711 μ-law 8kHz <-> PCM16 16kHz/24kHz codec into the shared Gemini Live + Thai Hybrid RAG engine, with instant barge-in (`clear`), DTMF `0` operator escalation, live `<Dial>` transfer, and call logs shown in `/channels`.
