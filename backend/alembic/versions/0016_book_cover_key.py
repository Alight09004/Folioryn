"""Add optional custom cover_storage_key to books.

Revision ID: 0016_book_cover_key
Revises: 0015_user_settings
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa


revision = "0016_book_cover_key"
down_revision = "0015_user_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("books", sa.Column("cover_storage_key", sa.String(length=512), nullable=True))


def downgrade() -> None:
    op.drop_column("books", "cover_storage_key")
