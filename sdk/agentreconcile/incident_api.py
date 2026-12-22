"""Typed reference-agent API wrapping the engine's incident fixtures."""

from typing import Annotated, Literal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .client import Client, EngineError, Mode, Route
from .live_api import router as live_router

app = FastAPI(title="AgentReconcile Incident Agent", version="0.1.0")
app.include_router(live_router)
client = Client()


class Investigation(BaseModel):
    scenario: Literal["rollback", "irrelevant", "history", "retrieval", "churn", "payment", "inventory",
                      "steady", "untrusted"] = "rollback"
    mode: Mode = "SELECTIVE"
    routing: Route = "FRESHNESS_AWARE"
    seed: int = 42
    deadline_ms: Annotated[int, Field(ge=1, le=120_000)] = 800
    congestion: Annotated[int, Field(ge=0, le=100)] = 45
    change_at_ms: Annotated[int, Field(ge=8, le=10_000)] = 70


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/investigate")
def investigate(request: Investigation) -> dict:
    try:
        return client.incident(**request.model_dump())
    except EngineError as error:
        raise HTTPException(error.status, "Investigation request rejected by engine") from error
    except OSError as error:
        raise HTTPException(502, "Engine unavailable") from error
