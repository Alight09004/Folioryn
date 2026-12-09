# Folioryn

**Private AI-Powered Book Translation, Bilingual Reading & Grounded RAG Workspace**

Folioryn is a private personal book workspace designed for Vietnamese readers. Every new account starts with an empty private library. Users upload their own books (`TXT`, `EPUB`, `DOCX`, or `PDF`), track durable ingestion and selective OCR progress, translate into Vietnamese with persistent glossary and character memory, read original and translated passages side by side, and ask book-grounded questions with verifiable source citations.

---

## Key Capabilities

- **Private Multi-User Workspace & NIST-Aligned Auth:**
  - Opaque revocable cookie sessions (`scrypt` hashing, `SHA-256` session tokens), `X-Folioryn-Request` CSRF guard, Origin allowlist, and strict owner-scoped authorization (`404` on cross-user access across PostgreSQL, R2, and Qdrant).
  - Registration follows NIST SP 800-63B-4 single-factor guidance (`>= 15` character passphrases, no arbitrary composition rules, common-password checks) while preserving compatibility with existing accounts.
  - Optional demo protection via `REGISTRATION_INVITE_CODE`, `DEMO_MAX_BOOKS_PER_USER`, `DEMO_MAX_ACTIVE_JOBS_PER_USER`, and per-IP/route rate limiting.
- **Universal Document Intelligence & Multilingual CJK Support:**
  - Supports `TXT`, `EPUB` (preserving `<ruby>/<rt>` furigana non-destructively), `DOCX`, native `PDF`, and selective page-aware `PDF` OCR (`Tesseract 5`).
  - Automatic source-language detection across **English (`en`)**, **French (`fr`)**, **Japanese (`ja`)**, **Korean (`ko`)**, **Simplified Chinese (`zh-cn`)**, **Traditional Chinese (`zh-tw`)**, and **Vietnamese (`vi`)** — including Pinyin-safe Han disambiguation and manual language correction in the Translation Workspace.
  - Canonical source versioning (`0011`–`0013`) and `DocumentBlock` page-range provenance.
- **Durable Translation & Book Memory:**
  - Gemini-first durable translation jobs with lease fencing, bounded retries, user/global token and cost budgets, and explicit owner-approved Ollama fallback.
  - Persistent **Glossary** (locked terms), **Character Memory** (roles, relationships, Vietnamese pronoun rules), and **Chapter Recaps**.
- **Book-Grounded RAG & Bilingual Reader:**
  - Multilingual `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384-d) retrieval on Qdrant (`QDRANT_PATH` locally or `QDRANT_URL` in cloud/Docker).
  - Server-side citation ID validation, fail-closed refusal when evidence is missing, truncation/fragment detection (`incomplete_generation`), and click-to-open source navigation in the Reader.
  - Bilingual Reader supporting **Parallel**, **Vietnamese**, and **Original** layouts, persisted highlights (`0014`), word/phrase marks, and reader themes (`Light`, `Sepia`, `Dark`).

---

## Project Structure

```text
backend/
  app/
    core/            # Database, auth, redacted JSON logging, rate limiting
    models/          # SQLAlchemy 2.x models (books, chapters, jobs, memory, identity)
    routers/         # Auth, storage, ingestion, retrieval, chat, translation
    services/        # Parsers (TXT/EPUB/DOCX/PDF), OCR, structure, RAG, translation, workers
  alembic/versions/  # Linear migrations 0001 through 0015_user_settings
  tests/             # Unit, parser, ownership, RAG/translation eval, and security suites
  Dockerfile         # Non-root FastAPI API image (CPU PyTorch, no OCR binaries)
  Dockerfile.worker  # Non-root worker image with Tesseract 5 + 12 EN/FR/VI/CJK packs
  .env.example       # Safe configuration template (no real credentials)
frontend/
  app/               # Next.js 16.5 App Router pages (/, /login, /library, /books/[bookId], /settings)
  components/        # Editorial workspace UI, Bilingual Reader, Chat, Memory, Translation
  e2e/               # Playwright browser E2E suite
docs/                # ARCHITECTURE.md, PROJECT_STATE.md, OCR_SETUP.md, EVALUATION_REPORT.md, OPERATIONS_RUNBOOK.md
docker-compose.yml   # Local/VPS container stack (Qdrant + API + isolated Worker)
```

---

## Local Development Setup

### 1. Backend (API + Workers)

Use Python 3.10+ (verified locally on Python 3.14). On Windows PowerShell:

```powershell
python -m venv backend/.venv
& backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env
```

Configure `backend/.env` with your Neon dev `DATABASE_URL`, `R2_*` (or `STORAGE_BACKEND=local`), and `GEMINI_API_KEY` / local `OLLAMA_HOST`. Then start the API and workers in separate terminals from `backend/`:

```powershell
# Terminal 1: FastAPI API
& .venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: Ingestion Worker (when PHASE_D1_PRIVATE_ENABLED=1)
& .venv/Scripts/python.exe -m app.services.ingestion_jobs

# Terminal 3: Translation Worker (when PHASE_C_PRIVATE_ENABLED=1)
& .venv/Scripts/python.exe -m app.services.translation_worker
```

### 2. Frontend (Next.js)

```powershell
Set-Location frontend
npm install
npm run dev
```

Open <http://127.0.0.1:3000> (API docs at <http://127.0.0.1:8000/docs>, readiness at <http://127.0.0.1:8000/ready>).

### 3. Docker Compose (API + Worker + Qdrant)

```powershell
docker compose up --build
```

The `worker` container runs as non-root `folioryn-worker` with Tesseract 5 (`eng`, `fra`, `vie`, `osd`, `jpn`, `jpn_vert`, `kor`, `kor_vert`, `chi_sim`, `chi_sim_vert`, `chi_tra`, `chi_tra_vert`), a `2G` memory limit, and `256M` `tmpfs` for temporary OCR files.

---

## Testing & Verification

### Backend Tests (Deterministic / Offline Safe)

```powershell
Set-Location backend
$env:HF_HUB_OFFLINE = "1"
& .venv/Scripts/python.exe -m pytest tests -v
```

- Live Neon (`test_phase_*_neon.py`), live Gemini (`RUN_LIVE_GEMINI_TESTS=1`), and private fixture tests are skipped by default unless explicitly opted in.

### Frontend Checks & Playwright E2E

```powershell
Set-Location frontend
npm run typecheck
npm run build
npx playwright test
```

---

## Database Migration & Operations Safety

- Always supply a direct, non-pooled Neon URL via `MIGRATION_DATABASE_URL` and set `MIGRATION_EXPECTED_ENDPOINT` before running `alembic upgrade head`.
- Never run migrations or destructive tests against Neon Primary without a branch snapshot and explicit approval.
- See [docs/OPERATIONS_RUNBOOK.md](docs/OPERATIONS_RUNBOOK.md), [docs/EVALUATION_REPORT.md](docs/EVALUATION_REPORT.md), [docs/PROJECT_STATE.md](docs/PROJECT_STATE.md), and [docs/OCR_SETUP.md](docs/OCR_SETUP.md) for detailed procedures and known limitations.
