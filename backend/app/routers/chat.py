
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, delete, select
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.auth import owner_id, owned_book
from app.models import Book, Conversation, ConversationMessage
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
    conversation_id: str | None = None


class ConversationCreate(BaseModel):
    book_id: str
    title: str = Field(default="Book conversation", min_length=1, max_length=255)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=255)


def _conversation(db: Session, conversation_id: str) -> Conversation:
    item = db.get(Conversation, conversation_id)
    if item is None:
        raise HTTPException(404, "Conversation not found")
    owned_book(db, item.book_id)
    return item


@router.post("/conversations", status_code=201)
def create_conversation(body: ConversationCreate, db: Session = Depends(get_db)):
    owned_book(db, body.book_id)
    item = Conversation(book_id=body.book_id, title=body.title.strip())
    db.add(item)
    db.commit()
    return {"id": item.id, "book_id": item.book_id, "title": item.title}


@router.get("/conversations")
def list_conversations(book_id: str | None = None, limit: int = Query(20, ge=1, le=100),
                       db: Session = Depends(get_db)):
    owner = owner_id(db)
    query = select(Conversation).join(Book).where(Book.owner_id == owner)
    if book_id:
        owned_book(db, book_id)
        query = query.where(Conversation.book_id == book_id)
    rows = db.scalars(query.order_by(Conversation.created_at.desc()).limit(limit)).all()
    return [{"id": x.id, "book_id": x.book_id, "title": x.title} for x in rows]


@router.patch("/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, body: ConversationUpdate, db: Session = Depends(get_db)):
    item = _conversation(db, conversation_id)
    cleaned = body.title.strip()
    if not cleaned:
        raise HTTPException(422, "Conversation title cannot be empty")
    item.title = cleaned
    db.commit()
    return {"id": item.id, "book_id": item.book_id, "title": item.title}


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, db: Session = Depends(get_db)):
    item = _conversation(db, conversation_id)
    db.execute(delete(ConversationMessage).where(ConversationMessage.conversation_id == conversation_id))
    db.delete(item)
    db.commit()
    return Response(status_code=204)


@router.get("/conversations/{conversation_id}/messages")
def conversation_messages(conversation_id: str, limit: int = Query(100, ge=1, le=100),
                          db: Session = Depends(get_db)):
    conversation = _conversation(db, conversation_id)
    rows = db.scalars(select(ConversationMessage).where(
        ConversationMessage.conversation_id == conversation_id).order_by(
        ConversationMessage.created_at,
        case((ConversationMessage.role == "user", 0), else_=1),
        ConversationMessage.id,
    ).limit(limit)).all()
    from app.services.citation_provenance import locator_for_span
    messages = []
    for row in rows:
        citations = json.loads(row.citations_json)
        for citation in citations:
            if citation.get("book_id") == conversation.book_id:
                citation["source_locator"] = locator_for_span(db, conversation.book_id,
                    citation.get("canonical_version"), citation.get("source_start"),
                    citation.get("source_end"), citation.get("source_locator"))
        messages.append({"id": row.id, "role": row.role, "content": row.content,
                         "citations": citations})
    return messages


@router.post("/ask")
def ask_question(request: AskRequest, db: Session = Depends(get_db)):
    owned_book(db, request.book_id)
    if request.conversation_id:
        conversation = _conversation(db, request.conversation_id)
        if conversation.book_id != request.book_id:
            raise HTTPException(404, "Conversation not found")
    readable = is_readable(db, request.book_id)
    db.rollback()
    if not readable:
        raise HTTPException(409, "Book is not ready")
    args = {"question": request.question, "book_id": request.book_id, "limit": request.top_k}
    owner = owner_id(db)
    if owner:
        args["owner_id"] = owner
    book = db.get(Book, request.book_id)
    if book.canonical_version:
        args["canonical_version"] = book.canonical_version
    if request.conversation_id:
        prior_rows = db.scalars(select(ConversationMessage).where(
            ConversationMessage.conversation_id == request.conversation_id).order_by(
            ConversationMessage.created_at.desc(),
            case((ConversationMessage.role == "assistant", 0), else_=1),
            ConversationMessage.id.desc(),
        ).limit(4)).all()
        if prior_rows:
            args["history"] = [{"role": row.role, "content": row.content} for row in reversed(prior_rows)]
    args["db"] = db
    result = ask_book(**args)
    from app.services.citation_provenance import locator_for_span
    for citation in result.get("citations", []):
        citation["source_locator"] = locator_for_span(db, citation["book_id"],
            citation.get("canonical_version"), citation.get("source_start"),
            citation.get("source_end"), citation.get("source_locator"))
    if request.conversation_id:
        db.add_all([
            ConversationMessage(conversation_id=request.conversation_id, role="user",
                                content=request.question, citations_json="[]"),
            ConversationMessage(conversation_id=request.conversation_id, role="assistant",
                                content=result["answer"],
                                citations_json=json.dumps(result.get("citations", []))),
        ])
        db.commit()
    return result
