# Folioryn

Context-Aware Book Translation & Retrieval-Augmented Reading Assistant

Folioryn is an AI-powered document intelligence platform designed to make long-form reading, translation, and knowledge retrieval more accessible, consistent, and interactive.

The project explores how Large Language Models (LLMs), Retrieval-Augmented Generation (RAG), semantic search, and persistent contextual memory can work together to address challenges in translating and understanding long-form documents.

Rather than treating each passage as an isolated input, Folioryn aims to preserve contextual information across chapters, maintain consistent terminology and character references, and provide evidence-grounded answers to questions about uploaded books.

## Current implementation

The current prototype is a FastAPI backend (version 0.2.0) for UTF-8 TXT upload,
chapter-aware chunking, semantic retrieval, and book questions with source citations.
Translation and persistent conversational memory are project goals, not implemented
features. There is currently no frontend application.

- Embeddings: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`,
  running locally on CPU with 384-dimensional vectors.
- Vector storage: embedded Qdrant in `backend/qdrant_storage/`; no Docker required.
- Answer generation: local Ollama by default, or Google Gemini with optional
  fallback to Ollama. Answers without valid source citations are refused.
- `/storage/upload` accepts UTF-8 TXT up to 5 MiB, stores the original in R2,
  and indexes at most 50 chunks. The older `/books/index` route keeps its 2 MiB limit.

## Project structure

```text
backend/
  app/main.py             # FastAPI application and upload preview
  app/routers/            # Retrieval and chat endpoints
  app/services/           # Chunking, embeddings, Qdrant, and LLM integration
  tests/                  # Automated tests and manual provider checks
  .env.example            # Configuration template; no real credentials
  requirements.txt
datasets/samples/test_book.txt
```

## Setup and run

Use Python 3.10 or newer with compatible PyTorch wheels. The project has been
checked locally with Python 3.14; dependencies are minimum-version requirements,
not a reproducible lockfile.

From the repository root, on Windows PowerShell:

```powershell
python -m venv backend/.venv
& backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
Copy-Item backend/.env.example backend/.env
Set-Location backend
& .venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On macOS/Linux, use `backend/.venv/bin/python` and `cp` for the corresponding
commands. Open <http://127.0.0.1:8000/docs> for interactive API documentation or
<http://127.0.0.1:8000/health> for the health check.

The embedding model is downloaded from Hugging Face on first use and cached
locally. For the default LLM provider, install and start Ollama and run
`ollama pull qwen2.5:3b` before asking questions.

To use Gemini, set `LLM_PROVIDER=gemini` and replace the `GEMINI_API_KEY`
placeholder in `backend/.env` with your own key. `GEMINI_MODEL` defaults to
`gemini-3.5-flash-lite`; availability depends on your account. Set
`FALLBACK_TO_OLLAMA=false` to disable local fallback. Only the variables in
`backend/.env.example` are currently read by the LLM configuration.

## API workflow

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Application health |
| POST | `/books/upload` | Validate TXT and return a preview; does not index |
| POST | `/books/index` | Upload and index TXT; returns a `book_id` |
| POST | `/storage/upload` | Store TXT in R2, create PostgreSQL metadata, and index it |
| GET | `/storage/books` | List book metadata (`offset` and `limit`, maximum 100) |
| GET | `/storage/books/{book_id}` | Get book metadata |
| GET | `/books/search?q=...&book_id=...&limit=5` | Semantic retrieval |
| POST | `/chat/ask` | Ask about an indexed book with citations |

Use `datasets/samples/test_book.txt` with `/books/index`, then send the returned
book ID to `/chat/ask`:

```json
{
  "question": "Who discovered the mysterious letter?",
  "book_id": "replace-with-returned-book-id",
  "top_k": 5
}
```

## Tests and dependency checks

From `backend/`:

```powershell
& .venv/Scripts/python.exe -m pip check
& .venv/Scripts/python.exe -m pytest tests -v
```

Embedding tests load the real local model and use in-memory Qdrant for indexing.
Most LLM tests mock provider calls. `test_real_gemini_call_if_credentials_available`
requires both a key and the explicit `RUN_LIVE_GEMINI_TESTS=1` opt-in.
The default suite never calls Gemini.
The `manual_*_check.py` and `list_gemini_models.py` scripts require the respective
provider and are not collected by pytest.

## Local data and credentials

Keep credentials only in the ignored `backend/.env`. Do not commit API keys,
virtual environments, model caches, logs, uploaded documents, or Qdrant storage.
The storage directory is created during indexing and remains local. This prototype
has no authentication or book ownership; the startup command binds it to localhost.
It is not ready for public multi-user deployment. The storage API needs a configured
PostgreSQL `books` table and R2 credentials. Alembic owns schema migration; its
initial revision must be validated and applied before deployment. The API does not
create or alter database tables on startup. Uploads run in FastAPI's thread pool and
complete in the request; a durable background worker and reconciliation process are
now available for private translation jobs. Upload/indexing remains synchronous.

## Database migration safety

The initial Alembic revision creates `books` in a fresh PostgreSQL database or
reconciles the inspected legacy schema. The legacy path locks the table and
refuses to run if it contains rows or has unexpected columns. It does not drop
tables or columns. Its downgrade deliberately refuses to discard data.

Run migrations with a direct, non-pooled Neon URL supplied in process memory as
`MIGRATION_DATABASE_URL`. Set `MIGRATION_EXPECTED_ENDPOINT` to the exact Neon
endpoint ID of the intended branch; the migration refuses another endpoint or
a pooled URL. The application `DATABASE_URL` is never a migration fallback.
Review the branch ID and endpoint before setting either variable. First run the
revision and the opt-in `tests/test_phase_a_neon.py` suite on an isolated Neon
branch. The integration test uses unique book IDs, a test-owned R2 object, and
temporary Qdrant storage. Do not point it at the primary branch.

The Book model has client-side defaults for its UUID and `updated_at` update
behavior. The migration does not add database defaults for those behaviors.
It adds only the model's explicit server defaults: zero for counts, `uploaded`
for status, and `now()` for creation and update timestamps. `init_db()` and the
manual table-creation script remain for compatibility but are not migration
tools and must not be run against an existing database.

## Phase C translation jobs (private development)

The additive `0004_translation_jobs` and `0005_refresh_attempt_scope` migrations
add book jobs, lease and attempt records, revision fingerprints, stale signals,
and cited recap proposals. Apply them only after `0002` and `0003`. Migrations
must be reviewed on an isolated Neon branch before a separate Primary promotion.
The worker refuses to start if the job table is absent.

Set `DATABASE_URL` to an **isolated** migrated branch in each process environment.
From `backend/`, start the API and worker in separate PowerShell terminals:

```powershell
$env:PHASE_C_PRIVATE_ENABLED = '1'
& .venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
$env:PHASE_C_PRIVATE_ENABLED = '1'
& .venv/Scripts/python.exe -m app.worker --poll-seconds 2
```

The new job API is disabled without the private flag. The flag and loopback
binding are not authentication; do not expose these routes to public clients.
Create a job with `POST /translation/books/{book_id}/jobs` and an
`Idempotency-Key` header. Read progress at `GET /translation/jobs/{job_id}`;
pause, resume, retry, and cancel use the corresponding POST paths. Completed
passages are available at the paginated `/translation/jobs/{job_id}/translations`
route, and cited recap/memory proposals at `/translation/jobs/{job_id}/proposals`.
`GET /translation/books/{book_id}/chapters` is read-only; `POST
/translation/books/{book_id}/chapters/materialize` persists chapter IDs.
The synchronous Phase B translate POST is available only while Phase C is off.

The worker reserves request, token, and estimated cost budget before each
provider call, including recap calls. It batches adjacent units with identical
context, validates ordered source IDs, and shrinks invalid batches to single
units. `max_batch_units` (1–8) trades fewer requests against failure isolation.
Missing provider usage retains the conservative reservation. Gemini jobs
require a server-configured blended cost rate; review the selected model's
current billing before setting it. A pause or cancel during an in-flight call
discards the response at the boundary, but the provider may still bill.
Fencing prevents an expired worker from accepting results; a crash before
commit can still require another external call.

Generated recaps are cited working context, never approved memory. Character
and glossary proposals require review. Approved facts use `known_from_chapter`
to prevent later discoveries from informing earlier chapters. Memory changes
produce stale signals without overwriting human corrections. The fixture in
`backend/tests/fixtures/phase_c_literary.txt` and its expectation JSON exercise
state, citation IDs, temporal context, and spoiler boundaries. These automated
checks do not establish literary adequacy; human review remains necessary.
