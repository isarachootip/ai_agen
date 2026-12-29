# System Architecture & External Integrations (`ai_agen`)

เอกสารสถาปัตยกรรมสำหรับทีม Dev & Architect แสดงการเชื่อมต่อระหว่างทุก Component ภายในระบบ **Thai AI Chat & Voice Agent SaaS** (`ai_agen`) และระบบภายนอกทั้งหมดตามโค้ดเบสปัจจุบัน

![ai_agen System Architecture](./diagrams/system-architecture.png)

---

## 1. System Architecture & Integrations (Mermaid)

```mermaid
flowchart LR
    %% ===== ZONE 1: CHANNELS & CLIENTS =====
    subgraph Z1["1. External Channels & Clients"]
        ADMIN["Shop Admin / Agent\nBrowser (HTTPS / WSS)"]
        LINE["LINE Official Account\nWebhook + Reply/Push API + Audio"]
        META["Meta (Facebook & Instagram)\nWebhook + Graph API + Audio"]
        WIDGET["Web Chat Widget\nembed.js + REST + WS PCM16"]
        TWILIO["Phone / SIP (Twilio)\nTwiML + WS G.711 u-law 8kHz"]
    end

    %% ===== ZONE 2: GATEWAY & APPLICATION CORE =====
    subgraph Z2["2. Gateway & Application Core (Docker Compose)"]
        CADDY["Caddy Gateway (:80)\n/api/* -> :8000 | /* -> :3000"]
        DASH["Next.js 15 Dashboard (:3000)\nThai UI: Knowledge, Channels,\nInbox, Playground, Billing, PDPA"]

        subgraph CORE["Backend Compute"]
            API["FastAPI Backend (:8000)\nRBAC/JWT, Rate Limit, Dedupe,\nFernet Crypto, Signed Media,\nLive Voice WS Bridge"]
            WORKER["ARQ Async Worker\ningest_document_job,\nprocess_line_event_job,\nCrons (Auto-return/Billing/PDPA)"]
            RAG["Hybrid Thai RAG Engine\nPyMuPDF/DOCX/XLSX -> PyThaiNLP\npgvector (Top 20) + tsvector (Top 20)\n-> RRF (Top 6) + Citations + Handoff"]
        end
    end

    %% ===== ZONE 3: DATA & STORAGE =====
    subgraph Z3["3. Data & Infrastructure"]
        PG["PostgreSQL 16 + pgvector (:5432)\nFORCE RLS (app_user + app.tenant_id)\nHNSW vector(1024) + GIN tsvector\nSECURITY DEFINER channel lookup"]
        REDIS["Redis 7 (:6379)\nARQ Queue, 2.5s Burst Debounce,\nPer-Tenant & Customer Rate Limit"]
        S3["MinIO / S3 Storage (:9000)\nKnowledge Docs & Voice Clips\n(voice/{tenant_id}/{conv_id}/...)"]
    end

    %% ===== ZONE 4: EXTERNAL SERVICES =====
    subgraph Z4["4. External Cloud & SaaS"]
        AI["AI & Voice Providers\nGemini (LLM, Embed 1024d, STT/TTS, Live)\nAnthropic Claude (LLM)\nOpenAI (Embed/STT/TTS) / bge-m3"]
        SUPA["Supabase Auth\nJWKS JWT Verification\n(+ Dev JWT in local dev)"]
        OMISE["Omise Billing\nCard Recurring + PromptPay QR\nPOST /webhooks/omise (HMAC)"]
        SENTRY["Sentry\nError Tracking & APM Traces"]
    end

    %% ===== CLIENT / CHANNEL CONNECTIONS =====
    ADMIN -->|"HTTPS / WSS"| CADDY
    LINE -->|"POST /webhooks/line/{id}\n(X-Line-Signature HMAC)"| CADDY
    META -->|"GET/POST /webhooks/facebook|instagram/{id}\n(X-Hub-Signature-256)"| CADDY
    WIDGET -->|"REST /widget/{id}/*\nWS /widget/{id}/live"| CADDY
    TWILIO -->|"POST /webhooks/phone/{id}\nWS /webhooks/phone/{id}/stream\n(X-Twilio-Signature)"| CADDY

    %% ===== GATEWAY ROUTING =====
    CADDY -->|"/*"| DASH
    CADDY -->|"/api/*"| API
    DASH -->|"REST + WS /playground/live"| API

    %% ===== CORE INTERNAL FLOWS =====
    API <-->|"Enqueue / Debounce 2.5s / Rate Limit"| REDIS
    REDIS <-->|"Consume Jobs & Crons"| WORKER
    API -->|"Sync Chat / Playground / Live Tools"| RAG
    WORKER -->|"Ingest & Async Channel Replies"| RAG

    %% ===== DATA LAYER =====
    API -->|"SQL (FORCE RLS)"| PG
    WORKER -->|"SQL (FORCE RLS)"| PG
    RAG -->|"Hybrid Cosine + FTS (FORCE RLS)"| PG
    API <-->|"Upload Docs / Stream Signed Audio"| S3
    WORKER <-->|"Read Docs / Store Voice Clips"| S3

    %% ===== EXTERNAL INTEGRATIONS =====
    RAG <-->|"HTTPS (Embed / Generate)"| AI
    API <-->|"WSS Live API / STT / TTS"| AI
    WORKER <-->|"HTTPS STT / TTS"| AI
    API -->|"JWKS Verify"| SUPA
    API <-->|"REST Checkout + HMAC Webhook"| OMISE
    WORKER -->|"Daily Billing Sweep"| OMISE
    API -.->|"Errors & Traces"| SENTRY
    WORKER -.->|"Errors & Traces"| SENTRY

    %% ===== OUTBOUND CHANNEL REPLIES =====
    WORKER -.->|"Reply / Push / Graph API"| LINE
    WORKER -.->|"Graph API"| META
    API -.->|"TwiML <Dial> Transfer"| TWILIO
```

---

## 2. Integration & Protocol Reference

| System / Integration | Endpoint / Protocol | Direction | Security / Auth | Role in `ai_agen` |
| :--- | :--- | :--- | :--- | :--- |
| **LINE Official Account** | `POST /webhooks/line/{channel_id}` & LINE Messaging / Data API | Bidirectional (HTTPS) | `X-Line-Signature` (HMAC-SHA256), `webhook_events` dedupe, Fernet-encrypted token | รับข้อความ/รูป/สลิป/Voice Note, แสดง Loading, Debounce 2.5s, ตอบกลับ (Reply -> Push fallback) |
| **Facebook & Instagram** | `GET/POST /webhooks/{facebook\|instagram}/{channel_id}` & Meta Graph API | Bidirectional (HTTPS) | `hub.verify_token`, `X-Hub-Signature-256`, SSRF-allowlisted CDN, Fernet token | รับ-ส่งแชทและ Voice Note จากเพจ FB และ IG DM ผ่าน Pipeline เดียวกับ LINE |
| **Web Chat Widget** | `GET /widget/{id}/embed.js`, `POST /widget/{id}/chat\|voice`, `WS /widget/{id}/live` | Bidirectional (HTTPS / WSS) | `allowed_origins` CORS/Origin check, Redis customer rate limit | แชทข้อความ, อัดเสียง (`MediaRecorder`), และคุยเสียงสด Full-duplex PCM16 บนเว็บลูกค้า |
| **Phone / SIP (Twilio)** | `POST /webhooks/phone/{id}`, `WS /webhooks/phone/{id}/stream` | Bidirectional (HTTPS / WSS) | `X-Twilio-Signature`, signed stream token, Fernet credentials | รับสายโทรศัพท์/SIP แปลง G.711 μ-law 8kHz <-> PCM16 คุยสดกับ Gemini Live + โอนสาย `<Dial>` เมื่อ Handoff หรือกด `0` |
| **AI & Voice Providers** | Google Gemini (`google-genai`), Anthropic Claude, OpenAI, Local `BAAI/bge-m3` | Outbound (HTTPS / WSS) | Provider API Keys (`.env`) | Embeddings (`vector(1024)`), Structured LLM Generation + Handoff, STT/TTS, Gemini Live Real-time Audio + Function Tools |
| **PostgreSQL 16 + pgvector** | `asyncpg` over TCP `:5432` | Internal (SQL) | Non-superuser `app_user` (`NOBYPASSRLS`) + `FORCE RLS` (`app.tenant_id`), `SECURITY DEFINER` lookup | เก็บข้อมูล Multi-tenant ทั้งหมด, Vector HNSW Cosine + PyThaiNLP `tsvector` GIN, Audit citations |
| **Redis 7 + ARQ** | Redis protocol `:6379` | Internal (TCP) | Internal Docker network | คิวงาน Async (`ingest_document_job`, `process_line_event_job`), Burst Debounce 2.5s, Rate Limit, Cron jobs |
| **MinIO / S3 Storage** | S3 API `:9000`, `GET /media/voice/{token}` | Internal + Signed HTTPS | S3 Access/Secret keys, time-limited HMAC signed media URL | เก็บไฟล์เอกสารต้นฉบับ (PDF/DOCX/XLSX/TXT) และไฟล์เสียง `voice/{tenant_id}/{conv_id}/...` |
| **Supabase Auth** | JWKS Endpoint (`SUPABASE_JWKS_URL`) | Outbound (HTTPS) | RS256/ES256 JWT + RBAC (`owner`, `admin`, `agent`, `is_super_admin`) | ยืนยันตัวตนผู้ใช้ Dashboard และ `/playground/live` (มี Dev JWT fallback เฉพาะ dev/test) |
| **Omise Billing** | Omise REST API + `POST /webhooks/omise` | Bidirectional (HTTPS) | `OMISE_SECRET_KEY`, `X-Omise-Signature` (HMAC) | ชำระเงินรายเดือนแบบตัดบัตรอัตโนมัติ (Grace 3 วัน) และ PromptPay QR + แจ้งเตือนต่ออายุ |
| **Sentry** | Sentry SDK (`SENTRY_DSN`) | Outbound (HTTPS) | DSN token | เก็บ Exception และ Performance Traces จากทั้ง `backend` และ `worker` |

---

## 3. Core Architectural Invariants

1. **Multi-Tenant Isolation (`FORCE RLS`)**: ทุก Query ของแอปทำงานผ่าน role `app_user` ที่ไม่มีสิทธิ์ bypass RLS โดยตั้งค่า `SET LOCAL app.tenant_id` ทุก Transaction; Webhook จะ resolve `tenant_id` จาก `channel_id` ผ่านฟังก์ชัน `SECURITY DEFINER` (`resolve_channel_tenant`) ก่อนเปิด Tenant session เสมอ
2. **Fast-200 Webhook + Async Processing**: Webhook ของ LINE/Meta ยืนยัน Signature -> Dedupe ใน `webhook_events` -> สะสมข้อความใน Redis Debouncer (2.5s) -> โยนเข้า ARQ Worker แล้วตอบ `200 OK` ทันทีเพื่อป้องกัน Timeout และ Retry storm
3. **Grounded Hybrid Thai RAG**: ค้นหาเอกสารด้วย `pgvector` Cosine (Top 20) + PyThaiNLP `tsvector` Keyword (Top 20) ผสานด้วย Reciprocal Rank Fusion (Top 6) พร้อมจำกัดบริบทใน XML tag ป้องกัน Prompt Injection และส่ง Handoff flag แบบ Structured Schema เมื่อตอบไม่ได้
4. **Unified Voice + Tool Grounding**: ทั้ง Real-time Web Voice และ Twilio Phone Stream ใช้ Live Voice Engine ร่วมกัน และเรียก `search_shop_knowledge` (ใต้ `FORCE RLS`) กับ `handoff_to_human` เป็น Real-time Function Tools ระหว่างสนทนา
