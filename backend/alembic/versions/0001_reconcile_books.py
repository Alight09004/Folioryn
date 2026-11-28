from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text


revision = "0001_reconcile_books"
down_revision = None
branch_labels = None
depends_on = None


LEGACY_COLUMNS = {
    "id", "filename", "title", "author", "character_count",
    "chunk_count", "chapter_count", "storage_key", "created_at", "updated_at",
}


def _constraints() -> None:
    op.create_unique_constraint("uq_books_storage_key", "books", ["storage_key"])
    for name, expression in (
        ("ck_books_size_bytes", "size_bytes >= 0"),
        ("ck_books_character_count", "character_count >= 0"),
        ("ck_books_chunk_count", "chunk_count >= 0"),
        ("ck_books_chapter_count", "chapter_count >= 0"),
    ):
        op.create_check_constraint(name, "books", expression)


def upgrade() -> None:
    connection = op.get_bind()
    inspector = inspect(connection)
    if not inspector.has_table("books", schema="public"):
        op.create_table(
            "books",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("filename", sa.String(255), nullable=False),
            sa.Column("title", sa.String(255)),
            sa.Column("author", sa.String(255)),
            sa.Column("storage_key", sa.String(1024)),
            sa.Column("size_bytes", sa.BigInteger()),
            sa.Column("character_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("chapter_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(30), nullable=False, server_default="uploaded"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_books_filename", "books", ["filename"])
    else:
        # Lock before checking emptiness so no concurrent insert can invalidate it.
        connection.execute(text("LOCK TABLE public.books IN ACCESS EXCLUSIVE MODE"))
        inspector = inspect(connection)
        actual = {column["name"] for column in inspector.get_columns("books", schema="public")}
        if actual != LEGACY_COLUMNS:
            raise RuntimeError("Legacy books schema differs from reviewed baseline")
        if connection.execute(text("SELECT count(*) FROM public.books")).scalar_one() != 0:
            raise RuntimeError("Legacy books table is populated; migration refused")
        if inspector.get_pk_constraint("books", schema="public")["constrained_columns"] != ["id"]:
            raise RuntimeError("Legacy books primary key differs from reviewed baseline")

        op.add_column("books", sa.Column("size_bytes", sa.BigInteger(), nullable=True))
        op.add_column("books", sa.Column("status", sa.String(30), nullable=False, server_default="uploaded"))
        for name, nullable in (
            ("id", False), ("filename", False), ("title", True),
            ("author", True), ("storage_key", True),
        ):
            length = 1024 if name == "storage_key" else 36 if name == "id" else 255
            op.alter_column("books", name, type_=sa.String(length), existing_type=sa.String(), existing_nullable=nullable)
        for name in ("character_count", "chunk_count", "chapter_count"):
            # These are server defaults in the mapped model, not merely ORM defaults.
            op.alter_column("books", name, existing_type=sa.Integer(), nullable=False, server_default="0")
        for name in ("created_at", "updated_at"):
            op.alter_column(
                "books", name,
                existing_type=sa.DateTime(timezone=False),
                type_=sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
                postgresql_using=f"{name} AT TIME ZONE 'UTC'",
            )

    _constraints()
    op.create_index("ix_books_status", "books", ["status"])


def downgrade() -> None:
    # Dropping newly used columns would discard application data.
    raise RuntimeError("Destructive downgrade refused; restore the test branch or use a forward repair")
