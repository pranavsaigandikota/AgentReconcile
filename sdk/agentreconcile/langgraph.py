"""Use the returned callable as a LangGraph node with scenario and investigation state keys."""

from .client import Client


def investigation_node(client: Client):
    def investigate(state: dict) -> dict:
        result = client.incident(state.get("scenario", "rollback"))
        return {"investigation": result}

    return investigate
