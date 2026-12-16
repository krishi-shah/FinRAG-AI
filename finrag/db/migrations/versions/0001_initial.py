"""Initial schema: filings, chunks with pgvector and full text search, XBRL facts.

Revision ID: 0001
Revises:
Create Date: 2026-12-16
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import TSVECTOR

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "filings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("accession", sa.String(25), nullable=False, unique=True),
        sa.Column("cik", sa.String(10), nullable=False, index=True),
        sa.Column("ticker", sa.String(10), nullable=False, index=True),
        sa.Column("company_name", sa.String(200), nullable=False),
        sa.Column("form", sa.String(10), nullable=False),
        sa.Column("fiscal_year", sa.Integer),
        sa.Column("fiscal_period", sa.String(4)),
        sa.Column("period_of_report", sa.Date),
        sa.Column("filed_at", sa.Date, nullable=False),
        sa.Column("primary_document", sa.String(200), nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_filings_ticker_form_year", "filings", ["ticker", "form", "fiscal_year"])

    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column(
            "filing_id",
            sa.Integer,
            sa.ForeignKey("filings.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("section", sa.String(20), nullable=False),
        sa.Column("section_title", sa.String(300), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("context", sa.Text, nullable=False),
        sa.Column("token_count", sa.Integer, nullable=False),
        sa.Column("embedding", Vector(1024)),
        sa.Column(
            "tsv", TSVECTOR, sa.Computed("to_tsvector('english', context || ' ' || text)", persisted=True)
        ),
        sa.UniqueConstraint("filing_id", "ordinal", name="uq_chunks_filing_ordinal"),
    )
    op.execute(
        "CREATE INDEX ix_chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops) "
        "WITH (m = 16, ef_construction = 64)"
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")

    op.create_table(
        "facts",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("cik", sa.String(10), nullable=False),
        sa.Column("ticker", sa.String(10), nullable=False),
        sa.Column("taxonomy", sa.String(20), nullable=False),
        sa.Column("concept", sa.String(200), nullable=False),
        sa.Column("label", sa.Text, nullable=False, server_default=""),
        sa.Column("unit", sa.String(30), nullable=False),
        sa.Column("value", sa.Numeric, nullable=False),
        sa.Column("fiscal_year", sa.Integer),
        sa.Column("fiscal_period", sa.String(4)),
        sa.Column("form", sa.String(10), nullable=False),
        sa.Column("period_start", sa.Date),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("accession", sa.String(25), nullable=False),
        sa.Column("filed_at", sa.Date, nullable=False),
        sa.Column("frame", sa.String(20)),
    )
    op.execute(
        "ALTER TABLE facts ADD CONSTRAINT uq_facts_identity UNIQUE NULLS NOT DISTINCT "
        "(accession, taxonomy, concept, unit, period_start, period_end)"
    )
    op.create_index("ix_facts_lookup", "facts", ["ticker", "concept", "fiscal_year", "fiscal_period"])


def downgrade() -> None:
    op.drop_table("facts")
    op.drop_table("chunks")
    op.drop_table("filings")
