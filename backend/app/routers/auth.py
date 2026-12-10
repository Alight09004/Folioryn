"""Private workspace registration, session, settings, export, and deletion endpoints."""

import hashlib
import hmac
import json
import logging
import os

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import (COOKIE, EMAIL, SESSION_DAYS, authenticated_db, new_session,
                           owner_id, password_hash, validate_browser_mutation, verify_password)
from app.core.rate_limit import enforce_rate_limit
from app.core.database import get_db
from app.models import (Book, CharacterFact, Conversation, ConversationMessage,
                        ExtractionRun, GlossaryEntry, LoginSession,
                        ReaderHighlight, SourceReprocessJob, User)
from app.models.translation import TranslationUsageAccount
from app.services.book_processing import delete_book_records
from app.services.retrieval import delete_book_vectors
from app.services.storage import delete_file

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Private Workspace Authentication"])


class LoginCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


_COMMON_WEAK_PASSWORDS = {
    "password1234567",
    "password12345678",
    "123456789012345",
    "1234567890123456",
    "qwertyuiopasdfg",
    "qwerty123456789",
    "letmein12345678",
    "welcome12345678",
    "foliorynpassword",
    "correcthorsebattery",
}


class RegisterCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=15, max_length=256)
    invite_code: str | None = Field(default=None, max_length=128)

    @field_validator("password")
    @classmethod
    def validate_nist_passphrase(cls, value: str) -> str:
        # NIST SP 800-63B-4: >= 15 chars for single-factor, passphrase-friendly,
        # no arbitrary composition rules, reject repetitive or common passwords.
        stripped = value.strip()
        if len(value) < 15 or not stripped:
            raise ValueError("Password or passphrase must be at least 15 characters")
        if len(set(stripped)) <= 2:
            raise ValueError("Password is too repetitive; choose a stronger passphrase")
        if stripped.lower() in _COMMON_WEAK_PASSWORDS:
            raise ValueError("This passphrase is too common; please choose another")
        return value


class Profile(BaseModel):
    id: str
    email: str
    display_name: str | None = None
    library_count: int
    preferences: dict = Field(default_factory=dict)


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    preferences: dict | None = None


class AccountDelete(BaseModel):
    password: str = Field(min_length=1, max_length=256)


_ALLOWED_PREF_VALUES = {
    "reader_theme": {"light", "sepia", "dark"},
    "reader_font_size": {"sm", "md", "lg"},
    "reader_layout": {"parallel", "vietnamese", "original"},
    "target_language": {"Vietnamese", "English"},
    "translation_tone": {"natural", "academic", "literal"},
}
_BOOL_PREF_KEYS = {"always_cite_sources", "consistent_glossary"}


def _parse_preferences(raw: str | None) -> dict:
    try:
        loaded = json.loads(raw or "{}")
        return loaded if isinstance(loaded, dict) else {}
    except (TypeError, ValueError):
        return {}


def _sanitize_preferences(incoming: dict, existing: dict) -> dict:
    merged = dict(existing)
    for key, allowed in _ALLOWED_PREF_VALUES.items():
        if key in incoming:
            val = incoming[key]
            if val not in allowed:
                raise HTTPException(422, f"Invalid preference value for {key}")
            merged[key] = val
    for key in _BOOL_PREF_KEYS:
        if key in incoming:
            merged[key] = bool(incoming[key])
    return merged


def _profile(db: Session, user: User) -> dict:
    count = db.scalar(select(func.count(Book.id)).where(Book.owner_id == user.id)) or 0
    return {
        "id": user.id,
        "email": user.email,
        "display_name": user.display_name,
        "library_count": count,
        "preferences": _parse_preferences(user.preferences_json),
    }


def _set_cookie(response: Response, token: str):
    samesite = os.getenv("AUTH_COOKIE_SAMESITE", "lax").lower()
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                        secure=os.getenv("AUTH_COOKIE_SECURE", "0") == "1",
                        samesite=samesite, path="/")


@router.post("/register", status_code=201, response_model=Profile,
             dependencies=[Depends(enforce_rate_limit("auth_register", 30, 60))])
def register(body: RegisterCredentials, request: Request, response: Response, db: Session = Depends(get_db)):
    validate_browser_mutation(request)
    expected_invite = (os.getenv("REGISTRATION_INVITE_CODE") or "").strip()
    if expected_invite and not hmac.compare_digest(body.invite_code or "", expected_invite):
        raise HTTPException(403, "Valid invite code is required to register on this demo")
    email = body.email.strip().lower()
    if not EMAIL.fullmatch(email):
        raise HTTPException(422, "A valid email address is required")
    local_part = email.split("@", 1)[0]
    if len(local_part) >= 4 and local_part in body.password.lower():
        raise HTTPException(422, "Passphrase should not contain your email address")
    user = User(email=email, password_hash=password_hash(body.password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Account already exists") from exc
    token = new_session(db, user)
    _set_cookie(response, token)
    return _profile(db, user)


@router.post("/login", response_model=Profile,
             dependencies=[Depends(enforce_rate_limit("auth_login", 30, 60))])
def login(body: LoginCredentials, request: Request, response: Response, db: Session = Depends(get_db)):
    validate_browser_mutation(request)
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid credentials")
    token = new_session(db, user)
    _set_cookie(response, token)
    return _profile(db, user)


@router.get("/me", response_model=Profile)
def me(db: Session = Depends(authenticated_db)):
    return _profile(db, db.get(User, owner_id(db)))


@router.patch("/me", response_model=Profile)
def update_me(body: ProfileUpdate, db: Session = Depends(authenticated_db)):
    user = db.get(User, owner_id(db))
    fields = body.model_fields_set
    if "display_name" in fields:
        cleaned = (body.display_name or "").strip()
        user.display_name = cleaned or None
    if "preferences" in fields and body.preferences is not None:
        current = _parse_preferences(user.preferences_json)
        updated = _sanitize_preferences(body.preferences, current)
        user.preferences_json = json.dumps(updated, ensure_ascii=False)
    db.commit()
    db.refresh(user)
    return _profile(db, user)


@router.get("/export")
def export_personal_data(db: Session = Depends(authenticated_db)):
    user = db.get(User, owner_id(db))
    books = db.scalars(select(Book).where(Book.owner_id == user.id).order_by(Book.created_at.desc())).all()
    book_ids = [b.id for b in books]

    highlights = []
    glossary = []
    characters = []
    conversations_out = []

    if book_ids:
        highlights = [
            {
                "id": h.id,
                "book_id": h.book_id,
                "chapter_id": h.chapter_id,
                "unit_id": h.unit_id,
                "color": h.color,
                "note": h.note,
                "created_at": h.created_at.isoformat() if h.created_at else None,
            }
            for h in db.scalars(
                select(ReaderHighlight).where(ReaderHighlight.owner_id == user.id)
            ).all()
        ]
        glossary = [
            {
                "id": g.id,
                "book_id": g.book_id,
                "source_term": g.source_term,
                "translation": g.translation,
                "target_language": g.target_language,
                "approval": g.approval,
            }
            for g in db.scalars(
                select(GlossaryEntry).where(GlossaryEntry.book_id.in_(book_ids))
            ).all()
        ]
        characters = [
            {
                "id": c.id,
                "book_id": c.book_id,
                "character_name": c.character_name,
                "fact_kind": c.fact_kind,
                "fact_key": c.fact_key,
                "fact_value": c.fact_value,
                "approval": c.approval,
            }
            for c in db.scalars(
                select(CharacterFact).where(CharacterFact.book_id.in_(book_ids))
            ).all()
        ]
        for conv in db.scalars(
            select(Conversation).where(Conversation.book_id.in_(book_ids))
        ).all():
            msgs = [
                {
                    "role": m.role,
                    "content": m.content,
                    "created_at": m.created_at.isoformat() if m.created_at else None,
                }
                for m in db.scalars(
                    select(ConversationMessage)
                    .where(ConversationMessage.conversation_id == conv.id)
                    .order_by(ConversationMessage.created_at)
                ).all()
            ]
            conversations_out.append({
                "id": conv.id,
                "book_id": conv.book_id,
                "title": conv.title,
                "messages": msgs,
            })

    books_out = []
    for b in books:
        item = b.to_dict()
        item.pop("storage_key", None)
        item.pop("normalized_storage_key", None)
        books_out.append(item)

    return {
        "profile": _profile(db, user),
        "books": books_out,
        "highlights": highlights,
        "glossary": glossary,
        "characters": characters,
        "conversations": conversations_out,
    }


@router.delete("/me", status_code=204)
def delete_me(response: Response, body: AccountDelete = Body(...), db: Session = Depends(authenticated_db)):
    user = db.get(User, owner_id(db))
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Mật khẩu xác nhận không đúng")

    user_books = db.scalars(select(Book).where(Book.owner_id == user.id)).all()
    for book in user_books:
        book_id = book.id
        storage_keys = delete_book_records(db, book)
        for key in storage_keys:
            try:
                delete_file(key)
            except Exception as exc:
                logger.warning("Storage cleanup failed during account deletion (%s): %s", key, type(exc).__name__)
        try:
            delete_book_vectors(book_id=book_id, owner_id=user.id)
        except Exception as exc:
            logger.warning("Vector cleanup failed during account deletion (%s): %s", book_id, type(exc).__name__)

    db.execute(delete(ReaderHighlight).where(ReaderHighlight.owner_id == user.id))
    db.execute(delete(TranslationUsageAccount).where(TranslationUsageAccount.owner_id == user.id))
    db.execute(delete(SourceReprocessJob).where(SourceReprocessJob.owner_id == user.id))
    db.execute(delete(ExtractionRun).where(ExtractionRun.owner_id == user.id))
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    db.delete(user)
    db.commit()
    response.delete_cookie(COOKIE, path="/")
    return Response(status_code=204)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(authenticated_db)):
    token = request.cookies.get(COOKIE, "")
    if token:
        session = db.get(LoginSession, hashlib.sha256(token.encode()).hexdigest())
        if session:
            db.delete(session)
            db.commit()
    response.delete_cookie(COOKIE, path="/")
