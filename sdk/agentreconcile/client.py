"""Dependency-free client and workflow declarations."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from typing import Iterator, Literal
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID

Mode = Literal["UNVALIDATED", "TTL", "FULL_RERUN", "VALIDATED_REPLAY", "SELECTIVE"]
Route = Literal["ROUND_ROBIN", "LEAST_LOADED", "STICKY", "PREFIX", "FRESHNESS_AWARE"]


class EngineError(RuntimeError):
    def __init__(self, status: int, message: str):
        self.status = status
        super().__init__(f"Engine returned HTTP {status}: {message}")


@dataclass(frozen=True)
class Observation:
    key: str
    value: str
    policy: Literal["HISTORICAL", "BOUNDED", "VERSIONED", "FRESH"] = "VERSIONED"
    maxAgeMs: int = 250
    asOfMs: int = 0


@dataclass(frozen=True)
class Step:
    id: str
    after: tuple[str, ...] = ()
    resource: str | None = None
    operation: Literal["READ", "JOIN", "DIAGNOSE"] = "JOIN"
    costMs: int = 5
    prefix: str = ""


@dataclass(frozen=True)
class Workflow:
    resources: tuple[Observation, ...]
    nodes: tuple[Step, ...]
    output: str
    changes: tuple[dict, ...] = field(default_factory=tuple)
    mode: Mode = "SELECTIVE"
    routing: Route = "FRESHNESS_AWARE"
    deadlineMs: int = 800
    maxAttempts: int = 5
    seed: int = 42
    congestion: int = 45


class Client:
    def __init__(self, base_url: str | None = None, token: str | None = None, timeout: float = 15):
        self.base_url = (base_url or os.getenv("AR_ENGINE_URL", "http://127.0.0.1:8080")).rstrip("/")
        self.token = token if token is not None else os.getenv("AR_TOKEN", "agentreconcile-local-demo")
        self.timeout = timeout

    def _open(self, path: str, payload: dict | None = None, extra_headers: dict | None = None):
        headers = {"Authorization": f"Bearer {self.token}"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        headers.update(extra_headers or {})
        request = Request(self.base_url + "/v1/" + path,
                          data=None if payload is None else json.dumps(payload).encode(), headers=headers)
        try:
            return urlopen(request, timeout=self.timeout)
        except HTTPError as error:
            with error:
                raise EngineError(error.code, error.reason) from error

    def _json(self, path: str, payload: dict | None = None, headers: dict | None = None):
        with self._open(path, payload, headers) as response:
            return json.load(response)

    def incident(self, scenario: str = "rollback", *, mode: Mode = "SELECTIVE",
                 routing: Route = "FRESHNESS_AWARE", seed: int = 42, deadline_ms: int = 800,
                 congestion: int = 45, change_at_ms: int = 70, persist: bool = True) -> dict:
        return self._json("incidents" if persist else "evaluate", {
            "scenario": scenario, "mode": mode, "routing": routing, "seed": seed,
            "deadlineMs": deadline_ms, "congestion": congestion, "changeAtMs": change_at_ms,
        })

    def run(self, workflow: Workflow) -> dict:
        return self._json("runs", asdict(workflow))

    def runs(self) -> list[dict]:
        return self._json("runs")

    def get(self, run_id: str) -> dict:
        return self._json(f"runs/{UUID(run_id)}")

    def replay(self, run_id: str) -> dict:
        return self._json(f"runs/{UUID(run_id)}/replay", {})

    def trace(self, run_id: str) -> Iterator[dict]:
        with self._open(f"runs/{UUID(run_id)}/trace", extra_headers={"Accept": "application/x-ndjson"}) as response:
            for line in response:
                if line.strip():
                    yield json.loads(line)

    def approve(self, run_id: str, key: str) -> dict:
        return self._json(f"runs/{UUID(run_id)}/approve", {}, {"Idempotency-Key": key})
