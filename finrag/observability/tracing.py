"""Langfuse tracing. Everything here is a no op when Langfuse keys are not configured, so local runs and tests
need no tracing backend."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from typing import Any

from finrag.config import get_settings

log = logging.getLogger(__name__)


@lru_cache
def get_langfuse():
    s = get_settings()
    if not s.langfuse_enabled:
        return None
    try:
        from langfuse import Langfuse

        return Langfuse(
            public_key=s.langfuse_public_key,
            secret_key=s.langfuse_secret_key,
            host=s.langfuse_host,
            release=s.release,
        )
    except Exception:  # pragma: no cover
        log.exception("Langfuse init failed; tracing disabled")
        return None


def langchain_callbacks() -> list[Any]:
    """LangGraph callback handler: one trace per graph run, with a span per node."""
    if get_langfuse() is None:
        return []
    from langfuse.langchain import CallbackHandler

    return [CallbackHandler()]


class _NoopObservation:
    id = None
    trace_id = None

    def update(self, **_: Any) -> _NoopObservation:
        return self


@contextmanager
def observation(name: str, *, as_type: str = "span", **kwargs: Any) -> Iterator[Any]:
    lf = get_langfuse()
    if lf is None:
        yield _NoopObservation()
        return
    with lf.start_as_current_observation(name=name, as_type=as_type, **kwargs) as obs:
        yield obs


def trace_attributes(
    *,
    session_id: str | None,
    user_id: str | None = None,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
):
    if get_langfuse() is None:
        return nullcontext()
    from langfuse import propagate_attributes

    s = get_settings()
    return propagate_attributes(
        session_id=session_id,
        user_id=user_id,
        tags=tags,
        trace_name="finrag.ask",
        metadata={"release": s.release, "agent_model": s.agent_model, **(metadata or {})},
    )


def current_trace_id() -> str | None:
    lf = get_langfuse()
    return lf.get_current_trace_id() if lf else None


def score(trace_id: str, name: str, value: float | str, comment: str | None = None) -> None:
    lf = get_langfuse()
    if lf is None:
        return
    lf.create_score(name=name, value=value, trace_id=trace_id, comment=comment)


def flush() -> None:
    lf = get_langfuse()
    if lf is not None:
        lf.flush()
