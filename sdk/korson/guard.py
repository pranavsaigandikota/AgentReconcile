"""Commit-time state guard and selective repair for registered tools."""

import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from time import monotonic
from typing import Literal
from uuid import uuid4

from .graph import Graph
from .model import Conflict, ContextSpan, Decision, Node, Principal, Tool, fingerprint
from .proof import export_bundle
from .receipts import export as export_receipts
from .store import Store

Mode = Literal["GUARD", "SHADOW"]


class Guard:
    def __init__(self, store: Store, tools: dict[str, Tool], *, receipt_key: bytes | None = None,
                 kv_markers: bool = False):
        """`kv_markers` adds prefix-truncation offsets for self-hosted inference that owns its KV cache."""
        if receipt_key is not None and len(receipt_key) < 32:
            raise ValueError("Receipt key must be at least 32 bytes")
        self.store = store
        self.tools = dict(tools)
        self.receipt_key = receipt_key
        self.kv_markers = kv_markers

    def open(self, principal: Principal, nodes: Iterable[Node], spans: Iterable[ContextSpan] = ()) -> str:
        return self.store.open(principal, Graph.build(nodes, spans))

    def event(self, principal: Principal, run: str, resource: str, sequence: int) -> str:
        graph = self.store.graph(principal, run)
        if type(sequence) is not int or not 0 <= sequence < 2**63 or resource not in graph.versions(graph.ancestors(())):
            raise ValueError("Invalid advisory event for this run")
        return self.store.advisory(principal, run, resource, sequence)

    def approve(self, approver: Principal, principal: Principal, run: str, tool: str,
                arguments: dict, *, ttl_seconds: float) -> None:
        if tool not in self.tools or not self.tools[tool].policy.accepts(arguments):
            raise ValueError("Cannot approve an unregistered intent")
        self.store.approve(approver, principal, run, self._intent(tool, arguments), ttl_seconds)

    @staticmethod
    def _intent(tool: str, arguments: dict) -> str:
        return fingerprint({"tool": tool, "arguments": arguments})

    def _check(self, principal: Principal, run: str, graph: Graph, tool: Tool, target: str,
               digest: str, deadline: float) -> tuple[Decision, dict[str, dict]]:
        if monotonic() >= deadline:
            return Decision("ABSTAIN", "ESCALATE", "DEADLINE_EXCEEDED"), {}
        policy = tool.policy
        try:
            expected = graph.versions(graph.ancestors(policy.roots))
        except ValueError:
            return Decision("ABSTAIN", "WITHHELD", "INCOMPLETE_DEPENDENCY_GRAPH"), {}
        required = {target, *policy.dependencies}
        if not required <= expected.keys() or any(value is None for value in expected.values()):
            return Decision("ABSTAIN", "ESCALATE", "INCOMPLETE_VERSIONS"), {}
        comparisons = {}
        manifest: dict[str, str] = {}
        unknown = False
        changed = set()
        for key, prior in sorted(expected.items()):
            try:
                remaining = deadline - monotonic()
                current = tool.version(principal, key, remaining) if remaining > 0 else None
            except (OSError, ValueError, sqlite3.Error):
                current = None
            comparisons[key] = {"expected": prior, "actual": current}
            if not current:
                unknown = True
            else:
                manifest[key] = current
                if current != prior:
                    changed.add(key)
        if monotonic() >= deadline:
            return Decision("ABSTAIN", "ESCALATE", "DEADLINE_EXCEEDED"), comparisons
        if unknown:
            return Decision("ABSTAIN", "ESCALATE", "VERSION_UNAVAILABLE"), comparisons
        if changed:
            dirty, reused, spans = graph.impact(changed)
            return Decision(
                "REPAIR_REQUIRED", "WITHHELD", "VERSION_DRIFT", manifest, dirty, reused, spans,
                invalidated_tool_calls=graph.tool_calls(changed),
                delta={key: {"t0": expected[key], "t1": manifest[key]} for key in sorted(changed)},
                truncate_prefix_at=graph.truncation(spans) if self.kv_markers else None,
            ), comparisons
        if not tool.enforceable(target, manifest):
            return Decision("ABSTAIN", "ESCALATE", "ATOMIC_PRECONDITION_UNAVAILABLE"), comparisons
        if policy.requires_approval and not self.store.approved(run, digest):
            return Decision("ABSTAIN", "ESCALATE", "APPROVAL_REQUIRED"), comparisons
        return Decision("ALLOW", "CHECKED", manifest=manifest), comparisons

    def _logged(self, principal: Principal, run: str, decision: Decision, *, mode: Mode, tool: str,
                digest: str, phase: str, metadata: dict | None = None) -> Decision:
        decision = replace(decision, decision_id=str(uuid4()), commit_receipt=None)
        metadata = metadata or {}
        registered = self.tools.get(tool)
        policy = asdict(registered.policy) if registered else None
        required = bool(registered and registered.policy.requires_approval)
        receipt = {
            "run": run, "actor": principal.actor, "decision_id": decision.decision_id, "mode": mode,
            "phase": phase, "tool": tool, "intent": digest, "verdict": decision.verdict,
            "status": decision.status, "reason": decision.reason,
            "versions": {name: {"t0": item["expected"], "t1": item["actual"]}
                         for name, item in metadata.get("versions", {}).items()},
            "drift": sorted(decision.delta), "repaired": list(decision.dirty), "reused": list(decision.reused),
            "discarded_spans": list(decision.discard_spans),
            "invalidated_tool_calls": list(decision.invalidated_tool_calls),
            "policy": policy, "policy_digest": fingerprint(policy) if policy else None,
            "approval": {"required": required,
                         "granted": self.store.approved(run, digest) if required and digest else None},
            "effect": decision.receipt,
        }
        sealed = self.store.append(principal, run, "decision", {
            "mode": mode, "tool": tool, "intent": digest, "phase": phase,
            "result": decision.wire(), **metadata,
        }, receipt=receipt, key=self.receipt_key)
        return replace(decision, commit_receipt=sealed)

    def receipts(self, principal: Principal) -> bytes:
        """The tenant's full receipt chain as JSONL, verifiable with `korson.receipts.verify_chain`."""
        return export_receipts(self.store.receipts(principal.tenant))

    @staticmethod
    def _prior(state: str, receipt: dict | None, mode: Mode) -> Decision | None:
        if state == "NEW":
            return None
        if state == "APPLIED":
            return Decision("ALLOW" if mode == "GUARD" else "ABSTAIN", "REPLAYED",
                            "STORED_RECEIPT", receipt=receipt)
        if state == "MISMATCH":
            return Decision("ABSTAIN", "WITHHELD", "IDEMPOTENCY_CONFLICT")
        return Decision("ABSTAIN", "ESCALATE", "IN_FLIGHT_OR_UNKNOWN_EFFECT")

    def invoke(self, principal: Principal, run: str, name: str, arguments: dict, key: str, *,
               mode: Mode = "GUARD", budget_ms: int = 3000) -> Decision:
        started = monotonic()
        if mode not in {"GUARD", "SHADOW"} or type(budget_ms) is not int or not 0 <= budget_ms <= 60_000:
            raise ValueError("Invalid invocation budget or mode")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
            raise ValueError("A bounded idempotency key is required")
        if not isinstance(arguments, dict):
            raise TypeError("Tool arguments must be an object")
        args = dict(arguments)
        tool = self.tools.get(name)
        try:
            self.store.events(principal, run) if tool is None else self.store.graph(principal, run)
        except KeyError:
            return Decision("ABSTAIN", "WITHHELD", "RUN_UNAVAILABLE")
        if tool is None or not tool.policy.accepts(args):
            return self._logged(principal, run, Decision("ABSTAIN", "WITHHELD", "EFFECT_POLICY_REJECTED"),
                                mode=mode, tool=name, digest="", phase="preflight")
        digest = self._intent(name, args)
        prior = self._prior(*self.store.existing(principal, run, key, digest), mode)
        if prior:
            return self._logged(principal, run, prior, mode=mode, tool=name, digest=digest, phase="retry")
        deadline = started + budget_ms / 1000
        try:
            graph = self.store.graph(principal, run)
        except KeyError:
            return Decision("ABSTAIN", "WITHHELD", "RUN_UNAVAILABLE")
        assessed, comparisons = self._check(principal, run, graph, tool, args["target"], digest, deadline)
        # Shadow assessment carries counterfactual information and grants no permit.
        initial = self._logged(principal, run, assessed, mode=mode, tool=name, digest=digest, phase="preflight",
                               metadata={"budget_ms": budget_ms, "policy": asdict(tool.policy),
                                         "versions": comparisons})
        if mode == "GUARD" and initial.verdict != "ALLOW":
            return initial
        try:
            prior = self._prior(*self.store.claim(principal, run, key, digest), mode)
        except KeyError:
            return Decision("ABSTAIN", "WITHHELD", "RUN_UNAVAILABLE")
        if prior:
            return self._logged(principal, run, prior, mode=mode, tool=name, digest=digest, phase="retry")
        try:
            if mode == "SHADOW":
                receipt = tool.original(principal, run, args, key, deadline)
                result = replace(initial, status="SHADOW_APPLIED", receipt=receipt)
            else:
                approval = digest if tool.policy.requires_approval else None
                receipt = tool.apply(principal, run, args, initial.manifest, key, deadline, approval)
                result = replace(initial, status="APPLIED", receipt=receipt)
            self.store.finish(principal, run, key, "APPLIED", receipt)
        except Conflict:
            self.store.finish(principal, run, key, "RELEASE")
            result, checked_again = self._check(principal, run, graph, tool, args["target"], digest, deadline)
            if result.verdict != "REPAIR_REQUIRED":
                result = Decision("ABSTAIN", "CONFLICT", "CONDITIONAL_APPLY_DECLINED")
            result = replace(result, status="CONFLICT")
            return self._logged(principal, run, result, mode=mode, tool=name, digest=digest, phase="apply",
                                metadata={"versions": checked_again, "attempted_manifest": initial.manifest})
        except Exception:  # noqa: BLE001 - adapter errors leave an unknown effect
            # An adapter error is ambiguous unless it explicitly proves a no-effect conflict.
            self.store.finish(principal, run, key, "UNKNOWN")
            result = Decision("ABSTAIN", "ESCALATE", "UNKNOWN_EFFECT")
        return self._logged(principal, run, result, mode=mode, tool=name, digest=digest, phase="apply",
                            metadata={"versions": comparisons, "attempted_manifest": initial.manifest,
                                      "counterfactual": mode == "SHADOW"})

    def repair(self, principal: Principal, run: str, decision: Decision, rebuild: Callable[[Node], Node]) -> str:
        stored = next((event["data"] for event in self.store.events(principal, run)
                       if event["kind"] == "decision"
                       and event["data"]["result"]["decision_id"] == decision.decision_id), None)
        if (not stored or stored["mode"] != "GUARD" or
                Decision.from_wire(stored["result"]) != replace(decision, commit_receipt=None)
                or decision.verdict != "REPAIR_REQUIRED"):
            raise ValueError("Repair requires a recorded guard decision for this run")
        graph = self.store.graph(principal, run)
        dirty = set(decision.dirty)
        refreshed = []
        for node in graph.nodes:
            updated = rebuild(node) if node.id in dirty else node
            if (updated.id != node.id or updated.after != node.after
                    or {item.resource for item in updated.reads} != {item.resource for item in node.reads}):
                raise ValueError("Repair cannot narrow or rewire declared dependencies")
            refreshed.append(updated)
        spans = tuple(span for span in graph.spans if span.id not in decision.discard_spans)
        successor = self.store.open(principal, Graph.build(refreshed, spans), replaces=run)
        self.store.append(principal, successor, "repair", {"from": run, "decision_id": decision.decision_id,
                          "recomputed": decision.dirty, "reused": decision.reused, "discarded": decision.discard_spans})
        return successor

    def proof(self, principal: Principal, run: str, key: bytes) -> bytes:
        return export_bundle(run, self.store.events(principal, run), key)
