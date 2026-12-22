"""Public, transport-independent contracts."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Literal, Protocol


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def fingerprint(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


@dataclass(frozen=True)
class Principal:
    tenant: str
    actor: str

    def __post_init__(self):
        if any(not value or len(value) > 128 for value in (self.tenant, self.actor)):
            raise ValueError("Tenant and actor must be nonempty and bounded")


@dataclass(frozen=True)
class Observation:
    resource: str
    version: str | None


@dataclass(frozen=True)
class Node:
    id: str
    after: tuple[str, ...] = ()
    reads: tuple[Observation, ...] = ()
    tool_call_id: str | None = None


@dataclass(frozen=True)
class ContextSpan:
    id: str
    node: str
    observation_nodes: tuple[str, ...]
    # Token offset in a self-hosted prompt prefix; hosted model APIs expose no KV cache to truncate.
    start_token: int | None = None


@dataclass(frozen=True)
class ToolPolicy:
    targets: tuple[str, ...]
    dependencies: tuple[str, ...] = ()
    roots: tuple[str, ...] = ()
    requires_approval: bool = False
    max_bytes: int = 4096
    max_targets: int = 1

    def accepts(self, args: dict) -> bool:
        return (set(args) == {"target", "value"} and isinstance(args["target"], str)
                and args["target"] in self.targets and self.max_targets >= 1
                and isinstance(args["value"], str) and len(canonical(args)) <= self.max_bytes)


@dataclass(frozen=True)
class Decision:
    verdict: Literal["ALLOW", "REPAIR_REQUIRED", "ABSTAIN"]
    status: str
    reason: str = ""
    manifest: dict[str, str] = field(default_factory=dict)
    dirty: tuple[str, ...] = ()
    reused: tuple[str, ...] = ()
    discard_spans: tuple[str, ...] = ()
    receipt: dict | None = None
    decision_id: str | None = None
    invalidated_tool_calls: tuple[str, ...] = ()
    delta: dict[str, dict] = field(default_factory=dict)
    truncate_prefix_at: int | None = None
    commit_receipt: dict | None = None

    def wire(self) -> dict:
        return asdict(self)

    @classmethod
    def from_wire(cls, row: dict) -> "Decision":
        tuples = ("dirty", "reused", "discard_spans", "invalidated_tool_calls")
        return cls(**{**row, **{key: tuple(row.get(key, ())) for key in tuples}})


class Conflict(RuntimeError):
    """The adapter verified that the attempted write had no effect."""


class UnknownEffect(RuntimeError):
    """The adapter could not establish whether a dispatched write took effect."""


class Tool(Protocol):
    policy: ToolPolicy

    def version(self, principal: Principal, resource: str, timeout: float) -> str | None: ...
    def enforceable(self, target: str, manifest: dict[str, str]) -> bool: ...
    def apply(self, principal: Principal, run: str, args: dict, manifest: dict[str, str],
              key: str, deadline: float, approval_digest: str | None) -> dict: ...
    def original(self, principal: Principal, run: str, args: dict, key: str, deadline: float) -> dict: ...
