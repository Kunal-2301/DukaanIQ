import json
import uuid
from collections.abc import Iterator
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import Field
from sqlalchemy.orm import Session

from app.copilot import service, usage
from app.copilot import tools as toolbox
from app.copilot.providers import UnavailableProvider, get_provider
from app.core.db import set_tenant
from app.core.deps import DB, StoreContext, get_db, store_perm
from app.core.schemas import Schema

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/copilot", tags=["copilot"])
# A session that stays open until a streamed answer has been sent (the default one closes before the response).
StreamDB = Annotated[Session, Depends(get_db, scope="request")]
Use = Annotated[StoreContext, Depends(store_perm("ai.copilot.use"))]
Usage = Annotated[StoreContext, Depends(store_perm("org.manage"))]


class ChatIn(Schema):
    message: str = Field(min_length=1, max_length=service.MAX_INPUT_CHARS)
    conversation_id: uuid.UUID | None = None


@router.get("/status")
def status(sc: Use) -> dict:
    p = get_provider()
    return {
        "provider": p.name,
        "model": p.model,
        "is_ai": p.is_ai,
        "label": "AI assistant" if p.is_ai else "Built-in assistant (rule-based, no AI model configured)",
        "error": str(p.error) if isinstance(p, UnavailableProvider) else None,
        "tools": [t.name for t in toolbox.tool_specs(sc)],
    }


@router.post("/chat")
def chat(body: ChatIn, sc: Use, db: DB) -> dict:
    out = service.chat(db, sc, body.message, body.conversation_id)
    db.commit()
    return out


@router.post("/chat/stream")
def chat_stream(body: ChatIn, sc: Use, db: StreamDB) -> StreamingResponse:
    """The same as /chat, answered as it is written: newline-delimited JSON events (`start`, `delta` with text,
    `reset`, `tool` with the lookup's name, then `done` with the saved message, or `error`). Rate limit, budget and
    conversation errors are refused before the stream starts, as normal error responses."""
    set_tenant(db, sc.org_id, user_id=sc.auth.user_id)
    started = service.begin(db, sc, body.message, body.conversation_id)

    def events() -> Iterator[bytes]:
        finished = False
        try:
            for ev in service.run(db, sc, started, stream=True):
                if ev["type"] == "done":
                    db.commit()  # saved before the client is told
                    finished = True
                yield (json.dumps(ev, ensure_ascii=False, default=str) + "\n").encode()
        except Exception:
            log.exception("copilot.stream_failed")
            db.rollback()
            yield (json.dumps({"type": "error", "message": "The answer could not be completed."}) + "\n").encode()
        finally:
            if not finished:  # the client went away mid-answer: keep the question and the metered usage
                try:
                    db.commit()
                except Exception:
                    db.rollback()

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations")
def conversations(sc: Use, db: DB) -> list[dict]:
    return service.list_conversations(db, sc)


@router.get("/conversations/{cid}")
def conversation(cid: uuid.UUID, sc: Use, db: DB) -> dict:
    c = service.get_conversation(db, sc, cid)
    return {
        "id": str(c.id),
        "title": c.title,
        "status": c.status,
        "messages": [service.message_dict(m) for m in service.messages(db, c)],
    }


@router.get("/conversations/{cid}/tool-calls")
def conversation_tool_calls(cid: uuid.UUID, sc: Use, db: DB) -> list[dict]:
    """The exact tool inputs/outputs behind each answer, so the owner can check where a number came from."""
    return service.tool_calls(db, sc, service.get_conversation(db, sc, cid))


@router.delete("/conversations/{cid}", status_code=204)
def archive(cid: uuid.UUID, sc: Use, db: DB) -> None:
    service.archive(db, sc, cid)
    db.commit()


@router.get("/usage")
def usage_summary(sc: Usage, db: DB) -> dict:
    tz = sc.auth.org.timezone if sc.auth.org else "Asia/Kolkata"
    return usage.summary(db, sc.org_id, tz)
