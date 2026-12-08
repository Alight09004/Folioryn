import hashlib
import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import (COOKIE, EMAIL, SESSION_DAYS, authenticated_db, new_session,
                           owner_id, password_hash, validate_browser_mutation, verify_password)
from app.core.database import get_db
from app.models import Book, LoginSession, User

router = APIRouter(prefix="/auth", tags=["Private Workspace Authentication"])


class LoginCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class RegisterCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)

    @field_validator("password")
    @classmethod
    def validate_password_complexity(cls, value: str) -> str:
        has_upper = any(ch.isupper() for ch in value)
        has_symbol = any(not ch.isalnum() and not ch.isspace() for ch in value)
        if not has_upper or not has_symbol:
            raise ValueError(
                "Password must be at least 8 characters and include at least one uppercase letter and one symbol"
            )
        return value


class Profile(BaseModel):
    id: str
    email: str
    library_count: int


def _profile(db: Session, user: User) -> dict:
    count = db.scalar(select(func.count(Book.id)).where(Book.owner_id == user.id)) or 0
    return {"id": user.id, "email": user.email, "library_count": count}


def _set_cookie(response: Response, token: str):
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                        secure=os.getenv("AUTH_COOKIE_SECURE", "0") == "1",
                        samesite="strict", path="/")


@router.post("/register", status_code=201, response_model=Profile)
def register(body: RegisterCredentials, request: Request, response: Response, db: Session = Depends(get_db)):
    validate_browser_mutation(request)
    email = body.email.strip().lower()
    if not EMAIL.fullmatch(email):
        raise HTTPException(422, "A valid email address is required")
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


@router.post("/login", response_model=Profile)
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


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(authenticated_db)):
    token = request.cookies.get(COOKIE, "")
    if token:
        session = db.get(LoginSession, hashlib.sha256(token.encode()).hexdigest())
        if session:
            db.delete(session)
            db.commit()
    response.delete_cookie(COOKIE, path="/")
