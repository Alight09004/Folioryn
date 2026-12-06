"""Add private account ownership and conversation history without touching legacy rows."""

from alembic import op
import sqlalchemy as sa

revision = "0007_private_workspace"
down_revision = "0006_universal_ingestion"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()))
    op.create_table("login_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()))
    op.create_index("ix_login_sessions_user_id", "login_sessions", ["user_id"])
    op.add_column("books", sa.Column("owner_id", sa.String(36),
                                     sa.ForeignKey("users.id"), nullable=True))
    op.create_index("ix_books_owner_id", "books", ["owner_id"])
    op.create_table("conversations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("book_id", sa.String(36), sa.ForeignKey("books.id"), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()))
    op.create_index("ix_conversations_book_id", "conversations", ["book_id"])
    op.create_table("conversation_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36), sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()))
    op.create_index("ix_conversation_messages_order", "conversation_messages",
                    ["conversation_id", "created_at"])


def downgrade():
    raise RuntimeError("Private workspace history must be preserved; use forward repair")
