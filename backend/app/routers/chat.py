
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.services.book_access import is_readable
from pydantic import BaseModel, Field

from app.services.rag import ask_book


router = APIRouter(
    prefix="/chat",
    tags=["Book RAG Assistant"],
)


class AskRequest(BaseModel):
    question: str = Field(
        min_length=3,
        max_length=1000,
    )
    book_id: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=8)


@router.post("/ask")
def ask_question(request: AskRequest, db: Session = Depends(get_db)):
    readable = is_readable(db, request.book_id)
    db.rollback()
    if not readable:
        raise HTTPException(409, "Book is not ready")
    return ask_book(
        question=request.question,
        book_id=request.book_id,
        limit=request.top_k,
    )
