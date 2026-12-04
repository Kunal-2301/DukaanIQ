import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import Field

from app.copilot import service, usage
from app.copilot import tools as toolbox
from app.copilot.providers import UnavailableProvider, get_provider
from app.core.deps import DB, StoreContext, store_perm
from app.core.schemas import Schema

router = APIRouter(prefix="/copilot", tags=["copilot"])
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
