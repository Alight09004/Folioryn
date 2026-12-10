import os
from pathlib import Path
import uuid
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from app.core.auth import authenticated_db
from app.core.database import get_db
from app.core.logging import configure_logging, request_id_var
from app.core.rate_limit import enforce_rate_limit
from app.routers.auth import router as auth_router
from app.routers.chat import router as chat_router
from app.routers.retrieval import router as retrieval_router
from app.routers.storage import router as storage_router
from app.routers.translation import router as translation_router
from app.routers.translation_jobs import router as translation_jobs_router
from app.routers.ingestion import router as ingestion_router
from app.services.retrieval import check_qdrant_ready

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
configure_logging(os.getenv("LOG_LEVEL", "INFO"))

app = FastAPI(
    title="Folioryn",
    version="0.3.0"
)

_origins = [
    item.strip().rstrip("/")
    for item in os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000").split(",")
    if item.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Folioryn-Request", "X-Request-ID"],
)


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
    token = request_id_var.set(rid)
    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        request_id_var.reset(token)


app.include_router(auth_router)
app.include_router(chat_router, dependencies=[Depends(authenticated_db), Depends(enforce_rate_limit("chat", 30, 60))])
app.include_router(storage_router, dependencies=[Depends(authenticated_db), Depends(enforce_rate_limit("storage", 60, 60))])
for protected_router in (retrieval_router, translation_router, translation_jobs_router, ingestion_router):
    app.include_router(protected_router, dependencies=[Depends(authenticated_db)])

MAX_FILE_SIZE = 2 * 1024 * 1024


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "Folioryn"}


@app.get("/ready")
def readiness_check(db=Depends(get_db)):
    checks = {"database": False, "qdrant": False}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = True
    except Exception:
        checks["database"] = False
    checks["qdrant"] = check_qdrant_ready()
    if not all(checks.values()):
        raise HTTPException(status_code=503, detail={"status": "degraded", "checks": checks})
    return {"status": "ready", "checks": checks}


@app.post("/books/upload")
async def upload_book(file: UploadFile = File(...), _=Depends(authenticated_db)):
    if not file.filename or not file.filename.lower().endswith(".txt"):
        raise HTTPException(
            status_code=400,
            detail="Only TXT files are supported"
        )

    content = await file.read(MAX_FILE_SIZE + 1)

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="File is too large"
        )

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=400,
            detail="File must use UTF-8 encoding"
        )

    if not text.strip():
        raise HTTPException(
            status_code=400,
            detail="File is empty"
        )

    return {
        "filename": file.filename,
        "characters": len(text),
        "preview": text[:500]
    }
