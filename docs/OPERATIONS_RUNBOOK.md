# Folioryn — Operations & Release Runbook

## 1. Environment & Readiness Checks
- **Liveness:** `GET /health` -> `200 {"status": "ok"}`
- **Readiness:** `GET /ready` -> `200` when Neon Postgres (`SELECT 1`) and Qdrant (`get_collections()`) respond; `503` otherwise.
- **Required Cloud Env:** `DATABASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`, `R2_*`, `GEMINI_API_KEY`, `GEMINI_COST_RATE_MICROUSD_PER_MILLION` (>0), `FRONTEND_ORIGIN`, `AUTH_COOKIE_SECURE=1`, `REGISTRATION_INVITE_CODE`.

## 2. Database Migration Preflight (Neon Dev -> Staging -> Primary)
1. Confirm target `DATABASE_URL` endpoint is **NOT** accidentally pointing at Primary during dev/staging work.
2. Create a Neon branch snapshot / instant restore point before upgrading Primary.
3. Run `alembic current`, `alembic upgrade head`, and `alembic check`.
4. Verify `GET /ready` returns `200` and run a read-only library/auth smoke check.
5. Prefer forward-fix migrations (`0016+`); restore the Neon snapshot if a catastrophic migration error occurs.

## 3. Qdrant Free Tier Maintenance & Recovery
- Qdrant Cloud Free clusters suspend after **7 days of inactivity** and delete after **4 weeks** of suspension.
- Schedule a weekly `GET /ready` (or `get_collections()`) keepalive ping.
- If a free cluster is deleted, provision a new cluster, update `QDRANT_URL`/`QDRANT_API_KEY`, and re-index active `canonical_version` chunks from Neon + R2.

## 4. Incident Troubleshooting & Single-Instance Rate Limiter
- **Single-Instance Rate Limiter Assumption:** `app/core/rate_limit.py` uses an in-memory sliding window (`_BUCKETS`). Deploy the FastAPI API as a **single Uvicorn worker (`--workers 1`)** for the portfolio MVP; if scaling horizontally to multiple API processes/containers, replace `_BUCKETS` with Redis/Upstash.
- **Stuck Ingestion/Translation Job:** Check worker logs (`request_id`, `job_id`) and wait for lease expiration reclaim (~60s) or restart the worker container.
- **Gemini 429 / Quota Exhausted:** Verify `GEMINI_COST_RATE_MICROUSD_PER_MILLION` and user/global caps; reading existing books and Book RAG remain operational when translation quota is reached.
- **Uploads > 4.5 MB Failing:** Ensure frontend uploads route directly to the FastAPI origin (`api.<domain>`) or presigned R2 URL, not through Vercel's 4.5 MB default serverless proxy.
