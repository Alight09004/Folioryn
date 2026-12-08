from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends
from app.core.auth import authenticated_db
from app.routers.auth import router as auth_router
from app.routers.chat import router as chat_router
from app.routers.retrieval import router as retrieval_router
from app.routers.storage import router as storage_router
from app.routers.translation import router as translation_router
from app.routers.translation_jobs import router as translation_jobs_router
from app.routers.ingestion import router as ingestion_router

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

app = FastAPI(
    title="Folioryn",
    version="0.2.0"
)

app.include_router(auth_router)
for protected_router in (retrieval_router, chat_router, storage_router,
                         translation_router, translation_jobs_router, ingestion_router):
    app.include_router(protected_router, dependencies=[Depends(authenticated_db)])

MAX_FILE_SIZE = 2 * 1024 * 1024


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "Folioryn"}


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
