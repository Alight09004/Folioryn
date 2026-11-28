import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from app.core.database import Base
from app.models import Book  # noqa: F401 - registers the table with Base


target_metadata = Base.metadata


def run_migrations_online() -> None:
    raw_url = os.environ.get("MIGRATION_DATABASE_URL")
    expected_endpoint = os.environ.get("MIGRATION_EXPECTED_ENDPOINT")
    if not raw_url or not expected_endpoint:
        raise RuntimeError("Migration URL and expected endpoint must be set")

    url = make_url(raw_url)
    host = url.host or ""
    if not host.startswith(expected_endpoint + ".") or "-pooler" in host:
        raise RuntimeError("Migration endpoint is unexpected or pooled")
    if url.drivername not in ("postgresql", "postgresql+psycopg"):
        raise RuntimeError("Migrations require PostgreSQL")

    engine = create_engine(
        url.set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
        connect_args={"connect_timeout": 10},
    )
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("Offline migrations are disabled for this guarded revision")
run_migrations_online()
