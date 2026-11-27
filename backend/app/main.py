from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException
from app.routers.chat import router as chat_router

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

from app.routers.retrieval import router as retrieval_router
app = FastAPI(
    title="Folioryn",
    version="0.2.0"
)
app.include_router(retrieval_router)
app.include_router(chat_router)

MAX_FILE_SIZE = 2 * 1024 * 1024


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "Folioryn"}


@app.post("/books/upload")
async def upload_book(file: UploadFile = File(...)):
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
