
from fastapi import APIRouter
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
def ask_question(request: AskRequest):
    return ask_book(
        question=request.question,
        book_id=request.book_id,
        limit=request.top_k,
    )
