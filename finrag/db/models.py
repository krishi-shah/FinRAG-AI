"""Relational schema: filings, chunks (with pgvector embeddings and a full text index) and XBRL facts."""

from __future__ import annotations

from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Titan Text Embeddings V2 at 1024 dimensions. Changing this needs a new migration and a re-embed.
EMBEDDING_DIM = 1024


class Base(DeclarativeBase):
    pass


class Filing(Base):
    __tablename__ = "filings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    accession: Mapped[str] = mapped_column(String(25), unique=True, nullable=False)
    cik: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    ticker: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    form: Mapped[str] = mapped_column(String(10), nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    fiscal_period: Mapped[str | None] = mapped_column(String(4))
    period_of_report: Mapped[date | None] = mapped_column(Date)
    filed_at: Mapped[date] = mapped_column(Date, nullable=False)
    primary_document: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    chunks: Mapped[list[Chunk]] = relationship(back_populates="filing", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_filings_ticker_form_year", "ticker", "form", "fiscal_year"),)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    filing_id: Mapped[int] = mapped_column(ForeignKey("filings.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    section: Mapped[str] = mapped_column(String(20), nullable=False)
    section_title: Mapped[str] = mapped_column(String(300), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)  # "text" or "table"
    text: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str] = mapped_column(Text, nullable=False)  # short header embedded with the text
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', context || ' ' || text)", persisted=True)
    )

    filing: Mapped[Filing] = relationship(back_populates="chunks")

    __table_args__ = (
        UniqueConstraint("filing_id", "ordinal", name="uq_chunks_filing_ordinal"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )


class Fact(Base):
    """One reported XBRL value from the SEC companyfacts API."""

    __tablename__ = "facts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    cik: Mapped[str] = mapped_column(String(10), nullable=False)
    ticker: Mapped[str] = mapped_column(String(10), nullable=False)
    taxonomy: Mapped[str] = mapped_column(String(20), nullable=False)
    concept: Mapped[str] = mapped_column(String(200), nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(30), nullable=False)
    value: Mapped[float] = mapped_column(Numeric, nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    fiscal_period: Mapped[str | None] = mapped_column(String(4))
    form: Mapped[str] = mapped_column(String(10), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    accession: Mapped[str] = mapped_column(String(25), nullable=False)
    filed_at: Mapped[date] = mapped_column(Date, nullable=False)
    frame: Mapped[str | None] = mapped_column(String(20))

    __table_args__ = (
        UniqueConstraint(
            "accession",
            "taxonomy",
            "concept",
            "unit",
            "period_start",
            "period_end",
            name="uq_facts_identity",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_facts_lookup", "ticker", "concept", "fiscal_year", "fiscal_period"),
    )
