"""Zero-rewrite commit proxy for agents on hosted models (HTTP APIs and MCP servers).

The proxy sits between an agent and the systems it calls. Reads pass through and record a T0 version
per run. A mutation re-reads that run's read set (T1) before it is forwarded; on drift the agent
receives a structured REPAIR_REQUIRED naming the tool calls whose results are stale. Hosted model
APIs expose no KV cache, so the proxy only ever names tool calls and versions.

HTTP: run = `X-Korson-Run`, tool call = `X-Korson-Tool-Call`. Every write in a run is treated as
depending on every read in that run, which over-invalidates rather than missing a dependency.
Active HTTP forwards only a registered write whose full observed read set is protected by the
upstream's strong target ETag and conditional write.
MCP: run = `Mcp-Session-Id`, tool call = `params._meta["korson/toolCallId"]` or the JSON-RPC id.
Configured read tools may be re-invoked to obtain T1. Active MCP writes require a managed
adapter that applies the mutation conditionally.
"""

import hmac
import json
import re
import secrets
from collections import OrderedDict
from dataclasses import dataclass
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from pathlib import Path
from threading import Lock, Thread
from time import time
from typing import Literal
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .adapters import LOOPBACK, _NoRedirect, _strong_tag, content_version, fixed_url
from .model import canonical, fingerprint
from .receipts import export
from .store import Store
from .wire import write_response_body

MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
       "transfer-encoding", "upgrade", "host", "content-length"}
CONDITIONAL = {"if-match", "if-none-match", "if-modified-since", "if-unmodified-since", "if-range",
               "idempotency-key", "content-type"}
MAX_BODY = 8 << 20
MAX_RUNS = 4096
MAX_READS = 256
Reply = tuple[int, list[tuple[str, str]], bytes]


@dataclass(frozen=True)
class Read:
    step: str
    tool_call_id: str
    version: str | None
    strong: bool
    probe: tuple


def _json(status: int, payload: dict, headers: list[tuple[str, str]] = ()) -> Reply:
    return status, [("Content-Type", "application/json"), *headers], canonical(payload)


class CommitProxy:
    def __init__(self, upstream: str, store: Store, *, mode: Literal["GUARD", "SHADOW"] = "GUARD",
                 receipt_key: bytes | None = None, unversioned: Literal["abstain", "hash"] = "abstain",
                 tenant: str = "pilot", trace: str | Path | None = None, mcp_tools: dict[str, dict] | None = None,
                 mcp_path: str = "/mcp", timeout: float = 10.0, probe_window_s: float = 2.0,
                 write_paths: dict[str, set[str]] | None = None):
        """`unversioned="hash"` accepts body digests as T0 for resources without strong ETags."""
        if mode not in {"GUARD", "SHADOW"} or unversioned not in {"abstain", "hash"}:
            raise ValueError("Unknown proxy mode")
        if receipt_key is not None and len(receipt_key) < 32:
            raise ValueError("Receipt key must be at least 32 bytes")
        for name, rule in (mcp_tools or {}).items():
            if rule.get("kind") not in {"read", "write"}:
                raise ValueError(f"MCP tool {name} needs kind read or write")
        self.upstream = fixed_url(upstream).rstrip("/")
        self.store, self.mode, self.key, self.unversioned = store, mode, receipt_key, unversioned
        self.tenant, self.mcp_tools, self.mcp_path, self.timeout = tenant, dict(mcp_tools or {}), mcp_path, timeout
        self.trace = Path(trace) if trace else None
        self.probe_window_s = probe_window_s
        self.write_paths = {path: frozenset(methods) for path, methods in (write_paths or {}).items()}
        if any(not path.startswith("/") or path.startswith("//") or not methods <= MUTATING
               for path, methods in self.write_paths.items()):
            raise ValueError("Write policy requires exact paths and registered mutation methods")
        self.scope_key = secrets.token_bytes(32)
        self.opener = build_opener(_NoRedirect())
        self.lock = Lock()
        self.reads: OrderedDict[str, dict[str, Read]] = OrderedDict()
        self.overflow: set[str] = set()
        self.pending: list[Thread] = []
        self.sequence = count(1)

    # Transport-independent entry point.
    def handle(self, method: str, path: str, headers: dict[str, str], body: bytes) -> Reply:
        headers = {name.lower(): value for name, value in headers.items()}
        endpoint = path.split("?")[0]
        handle = headers.get("x-korson-run") or (headers.get("mcp-session-id") if endpoint == self.mcp_path else None)
        run = handle or "unscoped"
        call = headers.get("x-korson-tool-call") or f"http-{next(self.sequence)}"
        if (not path.startswith("/") or path.startswith("//") or "\\" in path or len(run) > 256
                or len(call) > 256 or any(ord(character) < 32 for character in path)):
            return _json(400, {"error": "Invalid path, run or tool call ID"})
        authorization = [headers.get(name, "") for name in ("authorization", "cookie")]
        if any(authorization):
            run += ":" + hmac.digest(self.scope_key, canonical(authorization), "sha256").hex()[:24]
        outbound = {name: value for name, value in headers.items()
                    if name not in HOP and not name.startswith("x-korson-")}
        try:
            if method == "POST" and path.split("?")[0] == self.mcp_path:
                return self._mcp(run, outbound, body)
            if method in {"GET", "HEAD"}:
                return self._http_read(run, call, method, path, outbound)
            if method in MUTATING:
                if self.mode == "GUARD" and handle is None:
                    return _json(409, {"verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "RUN_HANDLE_REQUIRED"})
                return self._http_write(run, call, method, path, outbound, body)
            return self._forward(method, path, outbound, body)
        except OSError:
            return _json(502, {"verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "UPSTREAM_UNAVAILABLE"})

    def receipts(self) -> bytes:
        return export(self.store.receipts(self.tenant))

    def drain(self, timeout: float) -> None:
        with self.lock:
            pending, self.pending = self.pending, []
        for thread in pending:
            thread.join(timeout)

    # Upstream access.
    def _forward(self, method: str, path: str, headers: dict[str, str], body: bytes | None) -> Reply:
        data = None if method in {"GET", "HEAD"} else (body or b"")
        request = Request(self.upstream + path, data=data, method=method, headers=headers)
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except HTTPError as error:
            response = error
        with response:
            try:
                payload = response.read(MAX_BODY + 1)
            except HTTPException as error:
                raise OSError("Invalid upstream response framing") from error
            if len(payload) > MAX_BODY:
                raise OSError("Upstream response exceeds the proxy limit")
            return response.status, [(name, value) for name, value in response.headers.items()
                                     if name.lower() not in HOP], payload

    @staticmethod
    def _http_version(headers: list[tuple[str, str]], body: bytes | None) -> tuple[str | None, bool]:
        tag = next((value.strip() for name, value in headers if name.lower() == "etag"), "")
        if _strong_tag(tag):
            return tag, True
        return (content_version(body) if body is not None else None), False

    def _probe(self, read: Read, headers: dict[str, str]) -> str | None:
        headers = {name: value for name, value in headers.items() if name not in CONDITIONAL}
        try:
            if read.probe[0] == "http":
                status, response_headers, body = self._forward("GET", read.probe[1], headers, None)
                if not 200 <= status < 300:
                    return None
                version, strong = self._http_version(response_headers, body)
            else:
                result = self._mcp_call(read.probe[1], read.probe[2], headers)
                if result is None:
                    return None
                version, strong = self._mcp_version(read.probe[1], result)
        except (OSError, ValueError):
            return None
        return version if strong == read.strong else None

    # Read sets.
    def _remember(self, run: str, resource: str, read: Read, at: float) -> None:
        latency_ms = round((time() - at) * 1000, 3)
        with self.lock:
            reads = self.reads.setdefault(run, {})
            self.reads.move_to_end(run)
            if resource not in reads and len(reads) >= MAX_READS:
                self.overflow.add(run)
            elif self.mode == "SHADOW" or resource not in reads or reads[resource].version == read.version:
                reads[resource] = read
            while len(self.reads) > MAX_RUNS:
                evicted, _ = self.reads.popitem(last=False)
                self.overflow.discard(evicted)
        self._trace({"type": "step", "run": run, "id": read.step, "kind": "read", "at": at, "after": [],
                     "resource": resource, "version": self._usable(read), "tool_call_id": read.tool_call_id,
                     "latency_ms": latency_ms})

    def _usable(self, read: Read) -> str | None:
        return read.version if read.strong or self.unversioned == "hash" else None

    def _snapshot(self, run: str) -> tuple[dict[str, Read], bool]:
        with self.lock:
            return dict(self.reads.get(run, {})), run in self.overflow

    def _assess(self, run: str, reads: dict[str, Read], overflow: bool, headers: dict[str, str]) -> dict:
        outcome = {"verdict": "ALLOW", "disposition": "PROCEED", "reason": "CHECKED", "run": run,
                   "invalidated_tool_call_ids": [], "delta": {}, "versions": {}}
        if overflow:
            return {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "READ_SET_TOO_LARGE"}
        if not reads:
            return {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "READ_SET_UNAVAILABLE"}
        unversioned = sorted(name for name, read in reads.items() if self._usable(read) is None)
        if unversioned:
            return {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE",
                    "reason": "UNVERSIONED_DEPENDENCY", "unversioned": unversioned}
        missing = []
        for name in sorted(reads):
            current = self._probe(reads[name], headers)
            outcome["versions"][name] = {"t0": reads[name].version, "t1": current}
            self._trace({"type": "observe", "resource": name, "version": current, "at": time(), "source": "probe"})
            if current is None:
                missing.append(name)
            elif current != reads[name].version:
                outcome["delta"][name] = {"t0": reads[name].version, "t1": current}
        if missing:
            return {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "VERSION_UNAVAILABLE",
                    "unavailable": missing}
        if outcome["delta"]:
            calls = sorted({reads[name].tool_call_id for name in outcome["delta"]})
            return {**outcome, "verdict": "REPAIR_REQUIRED", "disposition": "REPAIR", "reason": "VERSION_DRIFT",
                    "invalidated_tool_call_ids": calls}
        return outcome

    def _record(self, outcome: dict, *, tool: str, call: str, status: str, effect: dict | None) -> dict:
        receipt = self.store.chain(self.tenant, {
            "run": outcome["run"], "mode": self.mode, "phase": "commit", "tool": tool, "tool_call_id": call,
            "verdict": outcome["verdict"], "status": status, "reason": outcome["reason"],
            "versions": outcome.get("versions", {}), "drift": sorted(outcome.get("delta", {})),
            "invalidated_tool_calls": outcome.get("invalidated_tool_call_ids", []),
            "unversioned": outcome.get("unversioned", []),
            "policy": {"tier": "proxy", "unversioned": self.unversioned},
            "policy_digest": fingerprint({"tier": "proxy", "unversioned": self.unversioned}),
            "approval": {"required": False, "granted": None}, "effect": effect,
        }, self.key)
        return {"sequence": receipt["sequence"], "hash": receipt["hash"]}

    @staticmethod
    def _public(outcome: dict, receipt: dict) -> dict:
        payload = {name: value for name, value in outcome.items() if name != "versions"}
        if outcome["verdict"] == "REPAIR_REQUIRED":
            payload["retry"] = "Re-run the invalidated tool calls, re-plan from their results, then retry the write."
        return {**payload, "receipt": receipt}

    def _write_step(self, run: str, call: str, target: str | None, reads: dict[str, Read], at: float) -> None:
        """Record a write once it has been dispatched or held; latency covers only that dispatch."""
        self._trace({"type": "step", "run": run, "id": f"{next(self.sequence)}:{call}", "kind": "write", "at": at,
                     "after": sorted(read.step for read in reads.values()), "resource": target or f"write:{call}",
                     "tool_call_id": call, "latency_ms": round((time() - at) * 1000, 3)})

    def _shadow(self, run: str, call: str, tool: str, target: str | None, reads: dict[str, Read],
                overflow: bool, headers: dict[str, str], effect: dict) -> None:
        # The write has already been dispatched: the target's later versions include its own effect.
        others = {name: read for name, read in reads.items() if name != target}

        def assess() -> None:
            outcome = self._assess(run, others, overflow, headers)
            self._record(outcome, tool=tool, call=call, status="SHADOW_APPLIED", effect=effect)

        thread = Thread(target=assess, daemon=True)
        with self.lock:
            self.pending.append(thread)
        thread.start()

    def _settle(self, run: str, target: str, read: Read | None) -> None:
        with self.lock:
            reads = self.reads.get(run)
            if reads is not None:
                if read is None:
                    reads.pop(target, None)
                else:
                    reads[target] = read

    # HTTP tier.
    def _http_read(self, run: str, call: str, method: str, path: str, headers: dict[str, str]) -> Reply:
        at = time()
        status, response_headers, body = self._forward(method, path, headers, None)
        if 200 <= status < 300:
            version, strong = self._http_version(response_headers, body if method == "GET" else None)
            self._remember(run, path, Read(f"{next(self.sequence)}:{call}", call, version, strong, ("http", path)), at)
        return status, response_headers, body

    def _http_write(self, run: str, call: str, method: str, path: str, headers: dict[str, str], body: bytes) -> Reply:
        reads, overflow = self._snapshot(run)
        tool = f"{method} {path.split('?')[0]}"
        if self.mode == "SHADOW":
            at = time()
            reply = self._forward(method, path, headers, body)
            self._write_step(run, call, path, reads, at)
            self._shadow(run, call, tool, path, reads, overflow, headers, {"http_status": reply[0]})
            self._after_http_write(run, call, path, reply, headers, probe=False)
            return reply
        outcome = self._assess(run, reads, overflow, headers)
        if method not in self.write_paths.get(path, ()):
            outcome = {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "WRITE_NOT_REGISTERED"}
        at = time()
        try:
            return self._guarded_http_write(run, call, method, path, headers, body, tool, reads, outcome)
        finally:
            self._write_step(run, call, path, reads, at)

    def _guarded_http_write(self, run: str, call: str, method: str, path: str, headers: dict[str, str],
                            body: bytes, tool: str, reads: dict[str, Read], outcome: dict) -> Reply:
        if outcome["verdict"] != "ALLOW":
            receipt = self._record(outcome, tool=tool, call=call, status="WITHHELD", effect=None)
            return _json(409, self._public(outcome, receipt), [("X-Korson-Verdict", outcome["verdict"])])
        guarded = reads.get(path)
        if (guarded is None or not guarded.strong or not guarded.version or set(reads) != {path}
                or headers.get("if-match", guarded.version) != guarded.version):
            outcome = {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE",
                       "reason": "ATOMIC_PRECONDITION_UNAVAILABLE"}
            receipt = self._record(outcome, tool=tool, call=call, status="WITHHELD", effect=None)
            return _json(409, self._public(outcome, receipt), [("X-Korson-Verdict", "ABSTAIN")])
        headers = {**headers, "if-match": guarded.version}
        try:
            reply = self._forward(method, path, headers, body)
        except OSError:
            outcome = {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE", "reason": "UNKNOWN_EFFECT"}
            receipt = self._record(outcome, tool=tool, call=call, status="ESCALATE", effect=None)
            return _json(502, self._public(outcome, receipt), [("X-Korson-Verdict", "ABSTAIN")])
        if reply[0] == 412:
            current = self._probe(guarded, headers)
            outcome = {**outcome, "verdict": "REPAIR_REQUIRED", "disposition": "REPAIR", "reason": "APPLY_CONFLICT",
                       "invalidated_tool_call_ids": [guarded.tool_call_id],
                       "delta": {path: {"t0": guarded.version, "t1": current}}}
            receipt = self._record(outcome, tool=tool, call=call, status="CONFLICT", effect={"http_status": 412})
            return _json(409, self._public(outcome, receipt), [("X-Korson-Verdict", "REPAIR_REQUIRED")])
        status = "APPLIED" if 200 <= reply[0] < 300 else "ESCALATE" if reply[0] >= 500 else "REJECTED"
        after = self._after_http_write(run, call, path, reply, headers, probe=True)
        receipt = self._record(outcome, tool=tool, call=call, status=status,
                               effect={"http_status": reply[0], "conditional": True, "post_write_version": after})
        verdict = "ALLOW" if status == "APPLIED" else "ABSTAIN"
        return reply[0], [*reply[1], ("X-Korson-Verdict", verdict), ("X-Korson-Receipt", receipt["hash"])], reply[2]

    def _after_http_write(self, run: str, call: str, path: str, reply: Reply, headers: dict[str, str], *,
                          probe: bool) -> str | None:
        """Re-baseline the target so the agent's own write is not reported as drift on its next write."""
        if not 200 <= reply[0] < 300:
            return None
        version, strong = self._http_version(reply[1], None)
        read = Read(f"{next(self.sequence)}:{call}", call, version, strong, ("http", path)) if version else None
        if read is None and probe:
            try:
                plain = {name: value for name, value in headers.items() if name not in CONDITIONAL}
                status, response_headers, body = self._forward("GET", path, plain, None)
                if 200 <= status < 300:
                    version, strong = self._http_version(response_headers, body)
                    read = Read(f"{next(self.sequence)}:{call}", call, version, strong, ("http", path))
            except OSError:
                read = None
        if self.mode == "SHADOW":
            self._settle(run, path, read)
        return read.version if read else None

    # MCP tier.
    def _mcp_call(self, name: str, arguments: dict, headers: dict[str, str]) -> dict | None:
        request = canonical({"jsonrpc": "2.0", "id": f"korson-probe-{next(self.sequence)}", "method": "tools/call",
                             "params": {"name": name, "arguments": arguments}})
        status, _, body = self._forward("POST", self.mcp_path, {**headers, "content-type": "application/json"}, request)
        if status != 200:
            return None
        result = json.loads(body).get("result")
        return result if isinstance(result, dict) and not result.get("isError") else None

    def _mcp_version(self, name: str, result: dict) -> tuple[str | None, bool]:
        field = self.mcp_tools.get(name, {}).get("version_field")
        structured = result.get("structuredContent")
        if field and isinstance(structured, dict) and isinstance(structured.get(field), str) and structured[field]:
            return structured[field], True
        return content_version(canonical({"content": result.get("content"), "structuredContent": structured})), False

    def _mcp_kind(self, name: str) -> str:
        if name in self.mcp_tools:
            return self.mcp_tools[name]["kind"]
        return "unknown"

    def _mcp(self, run: str, headers: dict[str, str], body: bytes) -> Reply:
        try:
            message = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return _json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON"}})
        if isinstance(message, list):
            if self.mode == "GUARD":
                return _json(400, {"jsonrpc": "2.0", "id": None, "error": {
                    "code": -32600, "message": "Guard does not accept batched requests"}})
            return self._forward("POST", self.mcp_path, headers, body)
        if not isinstance(message, dict) or message.get("method") != "tools/call":
            if self.mode == "SHADOW" or (isinstance(message, dict) and message.get("method") in {
                "initialize", "notifications/initialized", "server/discover", "tools/list", "ping",
            }):
                return self._forward("POST", self.mcp_path, headers, body)
            return _json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32601, "message": "Unsupported method"}})
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        name, arguments = params.get("name"), params.get("arguments") or {}
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _json(400, {"jsonrpc": "2.0", "id": message.get("id"),
                               "error": {"code": -32602, "message": "Invalid tool arguments"}})
        call = str(meta.get("korson/toolCallId") or f"jsonrpc:{message.get('id')}")[:256]
        rule = self.mcp_tools.get(name, {})
        resource = rule.get("resource") or f"{name}:{fingerprint(arguments)[:16]}"
        if self._mcp_kind(name) == "read":
            at = time()
            reply = self._forward("POST", self.mcp_path, headers, body)
            result = self._mcp_result(reply)
            if result is not None:
                version, strong = self._mcp_version(name, result)
                self._remember(run, resource, Read(f"{next(self.sequence)}:{call}", call, version, strong,
                                                   ("mcp", name, arguments)), at)
            return reply
        reads, overflow = self._snapshot(run)
        target = rule.get("resource")
        tool = f"mcp:{name}"
        if self.mode == "SHADOW":
            at = time()
            reply = self._forward("POST", self.mcp_path, headers, body)
            self._write_step(run, call, target, reads, at)
            self._shadow(run, call, tool, target, reads, overflow, headers, {"jsonrpc_status": reply[0]})
            if target:
                self._settle(run, target, None)
            return reply
        outcome = self._assess(run, reads, overflow, headers)
        if outcome["verdict"] == "ALLOW":
            outcome = {**outcome, "verdict": "ABSTAIN", "disposition": "ESCALATE",
                       "reason": "ATOMIC_PRECONDITION_UNAVAILABLE"}
        self._write_step(run, call, target, reads, time())
        receipt = self._record(outcome, tool=tool, call=call, status="WITHHELD", effect=None)
        payload = self._public(outcome, receipt)
        return _json(200, {"jsonrpc": "2.0", "id": message.get("id"), "result": {
            "content": [{"type": "text", "text": canonical(payload).decode()}],
            "structuredContent": payload, "isError": True}})

    @staticmethod
    def _mcp_result(reply: Reply) -> dict | None:
        try:
            result = json.loads(reply[2]).get("result") if reply[0] == 200 else None
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError):
            return None
        return result if isinstance(result, dict) and not result.get("isError") else None

    def _trace(self, row: dict) -> None:
        if self.trace is None:
            return
        line = json.dumps(row, sort_keys=True) + "\n"
        with self.lock, self.trace.open("a", encoding="utf-8") as handle:
            handle.write(line)


def serve_commit_proxy(proxy: CommitProxy, address: tuple[str, int] = ("127.0.0.1", 8787)) -> ThreadingHTTPServer:
    """Bind loopback only: the proxy forwards the caller's credentials and adds no authentication."""
    if address[0] not in LOOPBACK:
        raise ValueError("The commit proxy binds to a loopback address only")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.connection.settimeout(8)

        def dispatch(self):
            length_header = self.headers.get("Content-Length") or "0"
            if self.headers.get("Origin") or self.headers.get("Host") not in {
                    f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"}:
                status, headers, payload = _json(403, {"error": "Untrusted browser origin or host"})
            elif (not re.fullmatch(r"[0-9]{1,8}", length_header) or int(length_header) > MAX_BODY
                  or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) > 1):
                status, headers, payload = _json(413, {"error": "Request body must be sized and at most 8 MiB"})
            else:
                length = int(length_header)
                body = self.rfile.read(length) if length else b""
                status, headers, payload = proxy.handle(self.command, self.path, dict(self.headers.items()), body)
            self.send_response(status)
            for name, value in headers:
                if name.lower() not in HOP:
                    self.send_header(name, value)
            chunked = urlsplit(self.path).path == proxy.mcp_path and self.command != "HEAD"
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                write_response_body(self, payload, chunked=chunked)

        do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = dispatch

        def log_message(self, *args):
            return

    return ThreadingHTTPServer(address, Handler)
