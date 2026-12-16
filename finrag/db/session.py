from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from finrag.config import get_settings


def make_engine(url: str | None = None) -> Engine:
    engine = create_engine(
        url or get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5
    )

    @event.listens_for(engine, "connect")
    def _tune_hnsw(dbapi_conn, _record):  # pragma: no cover, depends on server version
        # pgvector 0.8 iterative scans keep filtered vector searches from returning too few rows.
        with dbapi_conn.cursor() as cur:
            try:
                cur.execute("SET hnsw.ef_search = 100")
                cur.execute("SET hnsw.iterative_scan = relaxed_order")
            except Exception:
                dbapi_conn.rollback()
        dbapi_conn.commit()

    return engine


@lru_cache
def get_engine() -> Engine:
    return make_engine()


@lru_cache
def _sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope(engine: Engine | None = None) -> Iterator[Session]:
    factory = sessionmaker(bind=engine, expire_on_commit=False) if engine else _sessionmaker()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def create_all(engine: Engine) -> None:
    """Create the schema directly (tests and local demos). Production uses Alembic migrations."""
    from finrag.db.models import Base

    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
