from fastapi import APIRouter, UploadFile, File, HTTPException, Query
from app.services.retrieval import index_book, search_book


router = APIRouter(prefix="/books", tags=["Book Retrieval"])

MAX_FILE_SIZE = 2 * 1024 * 1024


@router.post("/index")
async def index_uploaded_book(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".txt"):
        raise HTTPException(
            status_code=400,
            detail="Only TXT files are supported",
        )

    raw = await file.read(MAX_FILE_SIZE + 1)

    if len(raw) > MAX_FILE_SIZE:
        raise HTTPException(413, "File is too large")

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            400,
            "File must use UTF-8 encoding",
        )

    if not text.strip():
        raise HTTPException(400, "Document is empty")

    return index_book(file.filename, text)


@router.get("/search")
def search(
    q: str = Query(min_length=2),
    book_id: str | None = None,
    limit: int = Query(default=5, ge=1, le=10),
):
    return {
        "query": q,
        "results": search_book(
            question=q,
            book_id=book_id,
            limit=limit,
        ),
    }
