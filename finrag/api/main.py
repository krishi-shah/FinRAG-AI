"""HTTP API.

POST /ask          question in, verified cited answer out
POST /ask/stream   the same, as server sent events with one progress event per graph node
POST /feedback     thumbs up or down from the UI, stored as a Langfuse score on the answer's trace
GET  /health
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from functools import lru_cache
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from finrag import __version__
from finrag.agent.schemas import AnswerPayload
from finrag.agent.service import FinRAGAgent, build_default_agent
from finrag.observability import tracing

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="FinRAG", version=__version__)


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    thread_id: str | None = None
    user_id: str | None = None


class FeedbackRequest(BaseModel):
    trace_id: str
    value: int = Field(description="1 for helpful, 0 for not helpful")
    comment: str | None = Field(default=None, max_length=2000)


@lru_cache
def _default_agent() -> FinRAGAgent:
    return build_default_agent()


def get_agent() -> FinRAGAgent:
    return _default_agent()


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": __version__}


@app.post("/ask", response_model=AnswerPayload)
async def ask(req: AskRequest, agent: FinRAGAgent = Depends(get_agent)) -> AnswerPayload:
    try:
        payload = await run_in_threadpool(
            agent.ask, req.question, thread_id=req.thread_id, user_id=req.user_id
        )
    finally:
        tracing.flush()
    return payload


@app.post("/ask/stream")
async def ask_stream(req: AskRequest, agent: FinRAGAgent = Depends(get_agent)) -> EventSourceResponse:
    # The whole graph run happens on one worker thread, so tracing context managers enter and exit in the
    # same context; events cross to the event loop through a queue.
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def produce() -> None:
        try:
            for event in agent.stream(req.question, thread_id=req.thread_id):
                loop.call_soon_threadsafe(queue.put_nowait, event)
        except Exception as e:  # surface failures to the client instead of hanging the stream
            logging.getLogger(__name__).exception("stream failed")
            loop.call_soon_threadsafe(
                queue.put_nowait, {"event": "error", "message": f"{type(e).__name__}: {e}"}
            )
        finally:
            tracing.flush()
            loop.call_soon_threadsafe(queue.put_nowait, None)

    threading.Thread(target=produce, daemon=True).start()

    async def events():
        while (event := await queue.get()) is not None:
            yield {"event": event["event"], "data": json.dumps(event, default=str)}

    return EventSourceResponse(events())


@app.post("/feedback")
def feedback(req: FeedbackRequest) -> dict[str, str]:
    if req.value not in (0, 1):
        raise HTTPException(422, "value must be 0 or 1")
    tracing.score(req.trace_id, "user_feedback", float(req.value), req.comment)
    tracing.flush()
    return {"status": "recorded"}
