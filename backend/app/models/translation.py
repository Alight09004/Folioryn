import uuid
from datetime import datetime

from sqlalchemy import Boolean, BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def new_id() -> str:
    return str(uuid.uuid4())


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("book_id", "canonical_version", "ordinal",
                                      name="uq_chapters_book_version_ordinal"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id"), nullable=False, index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_start: Mapped[int] = mapped_column(Integer, nullable=False)
    source_end: Mapped[int] = mapped_column(Integer, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_byte_start: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_byte_end: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    canonical_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    document_role: Mapped[str] = mapped_column(String(30), nullable=False, default="main", server_default="main")
    structure_confidence: Mapped[str] = mapped_column(String(20), nullable=False, default="unverified", server_default="unverified")
    translate_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    source_locator: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SourceUnit(Base):
    __tablename__ = "source_units"
    __table_args__ = (UniqueConstraint("chapter_id", "ordinal"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id"), nullable=False, index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    source_start: Mapped[int] = mapped_column(Integer, nullable=False)
    source_end: Mapped[int] = mapped_column(Integer, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_locator: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_role: Mapped[str] = mapped_column(String(30), nullable=False, default="main", server_default="main")
    translate_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))


class ChapterSummary(Base):
    __tablename__ = "chapter_summaries"
    __table_args__ = (UniqueConstraint("chapter_id", "target_language"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id"), nullable=False, index=True)
    target_language: Mapped[str] = mapped_column(String(80), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    approval: Mapped[str] = mapped_column(String(20), nullable=False)
    provenance: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class TranslationRun(Base):
    __tablename__ = "translation_runs"
    __table_args__ = (UniqueConstraint("chapter_id", "target_language"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id"), nullable=False, index=True)
    target_language: Mapped[str] = mapped_column(String(80), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    error_code: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class TranslationRevision(Base):
    __tablename__ = "translation_revisions"
    __table_args__ = (UniqueConstraint("unit_id", "target_language", "revision"),
                      Index("uq_translation_revisions_machine_input", "unit_id", "target_language", "input_fingerprint",
                            unique=True, postgresql_where=text("input_fingerprint IS NOT NULL")),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    unit_id: Mapped[str] = mapped_column(ForeignKey("source_units.id"), nullable=False, index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("translation_runs.id"), nullable=False)
    target_language: Mapped[str] = mapped_column(String(80), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    translated_text: Mapped[str] = mapped_column(Text, nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    memory_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="complete")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("translation_jobs.id"), nullable=True, index=True)
    input_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)


class GlossaryEntry(Base):
    __tablename__ = "glossary_entries"
    __table_args__ = (UniqueConstraint("book_id", "source_term", "target_language"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id"), nullable=False, index=True)
    source_term: Mapped[str] = mapped_column(String(255), nullable=False)
    target_language: Mapped[str] = mapped_column(String(80), nullable=False)
    translation: Mapped[str] = mapped_column(String(255), nullable=False)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approval: Mapped[str] = mapped_column(String(20), nullable=False)
    provenance: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    known_from_chapter: Mapped[int | None] = mapped_column(Integer, nullable=True)


class GlossaryRevision(Base):
    __tablename__ = "glossary_revisions"
    __table_args__ = (UniqueConstraint("entry_id", "version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    entry_id: Mapped[str] = mapped_column(ForeignKey("glossary_entries.id"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    translation: Mapped[str] = mapped_column(String(255), nullable=False)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False)
    approval: Mapped[str] = mapped_column(String(20), nullable=False)
    provenance: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    known_from_chapter: Mapped[int | None] = mapped_column(Integer)


class CharacterFact(Base):
    __tablename__ = "character_facts"
    __table_args__ = (UniqueConstraint("book_id", "character_name", "fact_kind", "fact_key", "valid_from"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id"), nullable=False, index=True)
    character_name: Mapped[str] = mapped_column(String(255), nullable=False)
    fact_kind: Mapped[str] = mapped_column(String(30), nullable=False)
    fact_key: Mapped[str] = mapped_column(String(255), nullable=False)
    fact_value: Mapped[str] = mapped_column(String(500), nullable=False)
    valid_from: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    valid_until: Mapped[int | None] = mapped_column(Integer)
    approval: Mapped[str] = mapped_column(String(20), nullable=False)
    provenance: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    known_from_chapter: Mapped[int | None] = mapped_column(Integer, nullable=True)


class CharacterFactRevision(Base):
    __tablename__ = "character_fact_revisions"
    __table_args__ = (UniqueConstraint("fact_id", "version"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    fact_id: Mapped[str] = mapped_column(ForeignKey("character_facts.id"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fact_value: Mapped[str] = mapped_column(String(500), nullable=False)
    valid_until: Mapped[int | None] = mapped_column(Integer)
    approval: Mapped[str] = mapped_column(String(20), nullable=False)
    provenance: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    known_from_chapter: Mapped[int | None] = mapped_column(Integer)


class TranslationJob(Base):
    __tablename__ = "translation_jobs"
    __table_args__ = (
        CheckConstraint("max_attempts > 0 AND max_requests > 0 AND max_tokens > 0 AND max_batch_units > 0",
                        name="ck_translation_jobs_limits"),
        CheckConstraint("requests_used >= 0 AND tokens_used >= 0 AND cost_used_microusd >= 0",
                        name="ck_translation_jobs_usage"),
        Index("ix_translation_jobs_claim", "status", "next_attempt_at", "lease_expires_at"),
        Index("uq_translation_jobs_active_book_language", "book_id", "target_language", unique=True,
              postgresql_where=text("status IN ('queued','running','waiting_retry','paused','pause_requested','cancel_requested','awaiting_fallback_approval')"),
              sqlite_where=text("status IN ('queued','running','waiting_retry','paused','pause_requested','cancel_requested','awaiting_fallback_approval')")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    book_id: Mapped[str] = mapped_column(ForeignKey("books.id"), nullable=False, index=True)
    target_language: Mapped[str] = mapped_column(String(80), nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_version: Mapped[str | None] = mapped_column(String(64), index=True)
    request_key: Mapped[str] = mapped_column(String(120), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    desired_state: Mapped[str] = mapped_column(String(24), nullable=False, default="run")
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    refresh_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    max_requests: Mapped[int] = mapped_column(Integer, nullable=False)
    requests_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tokens_used: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    max_cost_microusd: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cost_used_microusd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_rate_microusd_per_million: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_batch_units: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_units: Mapped[int] = mapped_column(Integer, nullable=False)
    stale_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stale_reason: Mapped[str | None] = mapped_column(String(100))
    error_code: Mapped[str | None] = mapped_column(String(60))
    error_detail: Mapped[str | None] = mapped_column(String(60))
    provider_policy: Mapped[str] = mapped_column(String(24), nullable=False, default="pinned", server_default="pinned")
    execution_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    manual_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    style_instructions: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class TranslationAttempt(Base):
    __tablename__ = "translation_attempts"
    __table_args__ = (UniqueConstraint("job_id", "unit_ids", "attempt_number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("translation_jobs.id"), nullable=False, index=True)
    unit_ids: Mapped[str] = mapped_column(Text, nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    refresh_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(60))
    reserved_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    actual_tokens: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(120))
    execution_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    error_detail: Mapped[str | None] = mapped_column(String(60))
    estimated_input_tokens: Mapped[int | None] = mapped_column(Integer)
    estimated_output_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TranslationProviderSegment(Base):
    __tablename__ = "translation_provider_segments"
    __table_args__ = (UniqueConstraint("job_id", "generation"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("translation_jobs.id"), nullable=False, index=True)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    reason: Mapped[str] = mapped_column(String(60), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranslationFallbackProposal(Base):
    __tablename__ = "translation_fallback_proposals"
    __table_args__ = (UniqueConstraint("job_id", "execution_generation"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("translation_jobs.id"), nullable=False, index=True)
    execution_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    from_provider: Mapped[str] = mapped_column(String(20), nullable=False)
    from_model: Mapped[str] = mapped_column(String(120), nullable=False)
    to_provider: Mapped[str] = mapped_column(String(20), nullable=False)
    to_model: Mapped[str] = mapped_column(String(120), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(String(60), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TranslationUsageAccount(Base):
    __tablename__ = "translation_usage_accounts"
    __table_args__ = (UniqueConstraint("owner_id", "period"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    requests_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    tokens_reserved: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    cost_reserved_microusd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")


class TranslationProposal(Base):
    __tablename__ = "translation_proposals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("translation_jobs.id"), nullable=False, index=True)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    source_unit_ids: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="suggested")
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(40), nullable=False)
    source_max_chapter: Mapped[int] = mapped_column(Integer, nullable=False)
    sequence: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ChapterSummaryRevision(Base):
    __tablename__ = "chapter_summary_revisions"
    __table_args__ = (UniqueConstraint("summary_id", "version"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    summary_id: Mapped[str] = mapped_column(ForeignKey("chapter_summaries.id"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    provenance: Mapped[str] = mapped_column(String(255), nullable=False)
    approval: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TranslationStaleUnit(Base):
    __tablename__ = "translation_stale_units"
    __table_args__ = (UniqueConstraint("job_id", "unit_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(ForeignKey("translation_jobs.id"), nullable=False, index=True)
    unit_id: Mapped[str] = mapped_column(ForeignKey("source_units.id"), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
