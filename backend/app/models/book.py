import uuid
from datetime import datetime

from sqlalchemy import (
    String,
    Integer,
    BigInteger,
    DateTime,
    CheckConstraint,
    ForeignKey,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Book(Base):
    __tablename__ = "books"

    __table_args__ = (
        CheckConstraint(
            "size_bytes >= 0",
            name="ck_books_size_bytes",
        ),
        CheckConstraint(
            "character_count >= 0",
            name="ck_books_character_count",
        ),
        CheckConstraint(
            "chunk_count >= 0",
            name="ck_books_chunk_count",
        ),
        CheckConstraint(
            "chapter_count >= 0",
            name="ck_books_chapter_count",
        ),
    )

    # Book identity
    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    # Null preserves existing ownerless records, which are quarantined by D2 APIs.
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)

    # Book metadata
    filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
    )

    title: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    author: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    # Cloudflare R2 storage
    storage_key: Mapped[str | None] = mapped_column(
        String(1024),
        unique=True,
        nullable=True,
    )
    source_format: Mapped[str | None] = mapped_column(String(12), nullable=True)
    original_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    normalized_storage_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    normalized_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cover_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    canonical_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_language: Mapped[str | None] = mapped_column(String(40), nullable=True)
    extraction_status: Mapped[str | None] = mapped_column(String(30), nullable=True)

    size_bytes: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    # Processing statistics
    character_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    chunk_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    chapter_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    # Book processing status
    status: Mapped[str] = mapped_column(
        String(30),
        default="uploaded",
        server_default="uploaded",
        nullable=False,
        index=True,
    )

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    def to_dict(self):
        return {
            "id": self.id,
            "filename": self.filename,
            "title": self.title,
            "author": self.author,
            "storage_key": self.storage_key,
            "source_format": self.source_format,
            "original_sha256": self.original_sha256,
            "normalized_sha256": self.normalized_sha256,
            "canonical_version": self.canonical_version,
            "cover_storage_key": self.cover_storage_key,
            "source_language": self.source_language,
            "extraction_status": self.extraction_status,
            "size_bytes": self.size_bytes,
            "character_count": self.character_count,
            "chunk_count": self.chunk_count,
            "chapter_count": self.chapter_count,
            "status": self.status,
            "created_at": (
                self.created_at.isoformat()
                if self.created_at else None
            ),
            "updated_at": (
                self.updated_at.isoformat()
                if self.updated_at else None
            ),
        }
