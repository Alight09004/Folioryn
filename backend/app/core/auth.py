"""Revocable, opaque cookie sessions for the private development workspace.

This avoids passing owner IDs from clients. Public deployment additionally needs
email verification, account recovery, rate limits and operational monitoring.
"""

import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.identity import LoginSession, User

COOKIE = "folioryn_session"
SESSION_DAYS = 7
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    value = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1,
                           maxmem=64 * 1024 * 1024)
    return f"scrypt:32768:{salt.hex()}:{value.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, rounds, salt, expected = encoded.split(":")
        if scheme != "scrypt" or rounds != "32768":
            return False
        value = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                               n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(value, bytes.fromhex(expected))
    except (ValueError, MemoryError):
        return False


def validate_browser_mutation(request: Request) -> None:
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if request.headers.get("X-Folioryn-Request") != "1":
            raise HTTPException(403, "Request confirmation header is required")
        origin = request.headers.get("Origin")
        allowed_raw = os.getenv("FRONTEND_ORIGIN", "http://127.0.0.1:3000")
        allowed = {item.strip().rstrip("/") for item in allowed_raw.split(",") if item.strip()}
        if origin and origin.rstrip("/") not in allowed:
            raise HTTPException(403, "Request origin is not allowed")


def authenticated_db(request: Request, db: Session = Depends(get_db)) -> Session:
    validate_browser_mutation(request)
    token = request.cookies.get(COOKIE)
    if not token or len(token) > 128:
        raise HTTPException(401, "Sign in required")
    session = db.get(LoginSession, hashlib.sha256(token.encode("ascii", "ignore")).hexdigest())
    if session is None:
        raise HTTPException(401, "Session is invalid")
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires <= datetime.now(timezone.utc):
        raise HTTPException(401, "Session has expired")
    user = db.get(User, session.user_id)
    if user is None:
        raise HTTPException(401, "Account is unavailable")
    db.info["owner_id"] = user.id
    return db


def owner_id(db: Session) -> str | None:
    if "owner_id" not in db.info:
        raise HTTPException(401, "Sign in required")
    return db.info["owner_id"]


def owned_book(db: Session, book_id: str):
    from app.models.book import Book
    book = db.get(Book, book_id)
    owner = owner_id(db)
    if book is None or book.owner_id != owner:
        raise HTTPException(404, "Book not found")
    return book


def new_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.add(LoginSession(token_hash=hashlib.sha256(token.encode()).hexdigest(),
                        user_id=user.id,
                        expires_at=datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)))
    db.commit()
    return token
