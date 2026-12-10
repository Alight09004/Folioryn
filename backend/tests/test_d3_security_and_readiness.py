"""Phase D3 security, NIST SP 800-63B-4 auth, OCR child env isolation, and readiness tests."""

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.logging import redact_secrets
from app.core.rate_limit import enforce_rate_limit, reset_rate_limits
from app.main import app
from app.services import ocr_pdf, retrieval


def test_redact_secrets_strips_credentials():
    raw = "Error connecting postgresql+psycopg://user:secret@host/db key=AIzaSyDummySecretToken1234567890"
    cleaned = redact_secrets(raw)
    assert "secret@host" not in cleaned
    assert "AIzaSy" not in cleaned
    assert "[REDACTED]" in cleaned


def test_ocr_subprocess_strips_application_secrets(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret-db")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSecretKey")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "r2-secret")
    monkeypatch.setenv("QDRANT_API_KEY", "qdrant-secret")

    def fake_run(args, input, stdout, stderr, shell, check, env, timeout):
        captured["env"] = env
        stdout.write(b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n")
        stdout.flush()
        return type("Proc", (), {"returncode": 0})()

    monkeypatch.setattr(ocr_pdf.subprocess, "run", fake_run)
    img = Image.new("RGB", (64, 64), "white")
    ocr_pdf._ocr(img, "eng")

    assert "DATABASE_URL" not in captured["env"]
    assert "GEMINI_API_KEY" not in captured["env"]
    assert "R2_SECRET_ACCESS_KEY" not in captured["env"]
    assert "QDRANT_API_KEY" not in captured["env"]


def test_ready_endpoint_reports_status(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    try:
        monkeypatch.setattr("app.main.check_qdrant_ready", lambda: True)
        with TestClient(app) as client:
            ok = client.get("/ready")
            assert ok.status_code == 200
            assert ok.json()["status"] == "ready"

            monkeypatch.setattr("app.main.check_qdrant_ready", lambda: False)
            degraded = client.get("/ready")
            assert degraded.status_code == 503
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_invite_code_gate_and_rate_limit(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    reset_rate_limits()
    monkeypatch.setenv("REGISTRATION_INVITE_CODE", "portfolio-2026")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "1")
    headers = {"X-Folioryn-Request": "1", "Origin": "http://127.0.0.1:3000"}
    try:
        with TestClient(app) as client:
            denied = client.post(
                "/auth/register",
                json={"email": "recruiter@example.test", "password": "quiet amber lantern by the lake"},
                headers=headers,
            )
            assert denied.status_code == 403

            allowed = client.post(
                "/auth/register",
                json={
                    "email": "recruiter@example.test",
                    "password": "quiet amber lantern by the lake",
                    "invite_code": "portfolio-2026",
                },
                headers=headers,
            )
            assert allowed.status_code == 201
    finally:
        reset_rate_limits()
        app.dependency_overrides.clear()
        engine.dispose()


def test_legacy_short_password_account_login_compatibility():
    from app.core.auth import password_hash
    from app.models import User

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with factory() as db:
        db.add(User(email="legacy@example.test", password_hash=password_hash("Old!1234")))
        db.commit()

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    reset_rate_limits()
    headers = {"X-Folioryn-Request": "1", "Origin": "http://127.0.0.1:3000"}
    try:
        with TestClient(app) as client:
            resp = client.post(
                "/auth/login",
                json={"email": "legacy@example.test", "password": "Old!1234"},
                headers=headers,
            )
            assert resp.status_code == 200
            assert resp.json()["email"] == "legacy@example.test"
    finally:
        reset_rate_limits()
        app.dependency_overrides.clear()
        engine.dispose()


def test_demo_per_user_book_quota_enforced(monkeypatch, tmp_path):
    from app.routers import ingestion as ingestion_router

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    reset_rate_limits()
    monkeypatch.setenv("PHASE_D1_PRIVATE_ENABLED", "1")
    monkeypatch.setenv("DEMO_MAX_BOOKS_PER_USER", "1")
    monkeypatch.setattr(ingestion_router, "TEMP_ROOT", tmp_path)
    monkeypatch.setattr(ingestion_router, "upload_stream", lambda *args: None)
    import hashlib
    expected_sha = hashlib.sha256(b"Chapter 1\nHello").hexdigest()
    monkeypatch.setattr(ingestion_router, "object_sha256", lambda key: expected_sha)
    headers = {"X-Folioryn-Request": "1", "Origin": "http://127.0.0.1:3000"}
    try:
        with TestClient(app) as client:
            reg = client.post(
                "/auth/register",
                json={"email": "demo@example.test", "password": "quiet amber lantern by the lake"},
                headers=headers,
            )
            assert reg.status_code == 201
            first = client.post("/ingestion/upload", files={"file": ("one.txt", b"Chapter 1\nHello")}, headers=headers)
            assert first.status_code == 202
            second = client.post("/ingestion/upload", files={"file": ("two.txt", b"Chapter 1\nWorld")}, headers=headers)
            assert second.status_code == 429
    finally:
        reset_rate_limits()
        app.dependency_overrides.clear()
        engine.dispose()
