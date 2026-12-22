"""Authenticated REST and modern sessionless MCP tool proxy for local use."""

import hmac
import json
import sqlite3
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .graph import Graph
from .guard import Guard, Mode
from .model import Principal, canonical
from .wire import write_response_body

MCP_VERSION = "2026-07-28"
_META = "io.modelcontextprotocol/"
_SERVER = {_META + "serverInfo": {"name": "korson", "version": "0.3.0"}}
_ENVELOPE = {"run", "tool", "arguments", "key", "budget_ms"}


class Proxy:
    def __init__(self, guard: Guard, tokens: dict[str, Principal], *, proof_key: bytes,
                 mode: Mode = "GUARD", origins: tuple[str, ...] = ()):
        if not tokens or any(len(token) < 20 for token in tokens) or len(proof_key) < 32:
            raise ValueError("Configure independent strong bearer tokens and a proof key")
        if mode not in {"GUARD", "SHADOW"}:
            raise ValueError("Invalid deployment mode")
        self.guard = guard
        self.tokens = {sha256(token.encode()).digest(): principal for token, principal in tokens.items()}
        self.proof_key = proof_key
        self.mode = mode
        self.origins = frozenset(origins)

    def authenticate(self, header: str) -> Principal | None:
        if not header.startswith("Bearer "):
            return None
        digest = sha256(header[7:].encode()).digest()
        return next((principal for key, principal in self.tokens.items() if hmac.compare_digest(key, digest)), None)

    def invoke(self, principal: Principal, params: dict) -> dict:
        if (not _ENVELOPE.issuperset(params) or not {"run", "tool", "arguments", "key"} <= params.keys()
                or not all(isinstance(params[name], str) for name in ("run", "tool", "key"))):
            raise ValueError("Invalid invocation envelope")
        return self.guard.invoke(
            principal, params["run"], params["tool"], params["arguments"], params["key"],
            mode=self.mode, budget_ms=params.get("budget_ms", 3000),
        ).wire()

    def mcp(self, principal: Principal, body: dict, headers) -> tuple[int, dict]:
        request_id = body.get("id")
        method = body.get("method")
        params = body.get("params", {})

        def error(code: int, message: str, status: int = 200, data: dict | None = None) -> tuple[int, dict]:
            return status, {"jsonrpc": "2.0", "id": request_id if type(request_id) in (str, int) else None,
                            "error": {"code": code, "message": message, **({"data": data} if data else {})}}

        if (body.get("jsonrpc") != "2.0" or type(request_id) not in (str, int)
                or not isinstance(method, str) or not isinstance(params, dict)):
            return error(-32600, "Invalid request", 400)
        meta = params.get("_meta")
        if not isinstance(meta, dict) or not isinstance(meta.get(_META + "clientCapabilities"), dict):
            return error(-32602, "Modern per-request metadata required", 400)
        version = meta.get(_META + "protocolVersion")
        if (headers.get("Mcp-Protocol-Version") != version or headers.get("Mcp-Method") != method
                or (method == "tools/call" and headers.get("Mcp-Name") != params.get("name"))):
            return error(-32020, "Request headers do not match the tool call", 400)
        if version != MCP_VERSION:
            return error(-32022, "Unsupported protocol version", 400,
                         {"supported": [MCP_VERSION], "requested": version})
        if method == "server/discover":
            result = {"supportedVersions": [MCP_VERSION], "capabilities": {"tools": {}},
                      "ttlMs": 0, "cacheScope": "private", "resultType": "complete"}
        elif method == "tools/list":
            result = {"tools": [
                {"name": name, "description": "Registered version-checked mutation",
                 "inputSchema": {"type": "object", "additionalProperties": False,
                                 "properties": {key: {"type": "string"} for key in
                                                ("korson_run", "korson_key", "target", "value")},
                                 "required": ["korson_run", "korson_key", "target", "value"]},
                 "annotations": {"readOnlyHint": False, "destructiveHint": True}}
                for name in sorted(self.guard.tools)
            ]}
        elif method == "tools/call":
            arguments = params.get("arguments")
            if not isinstance(arguments, dict) or not {"korson_run", "korson_key"} <= arguments.keys():
                return error(-32602, "A run handle and invocation key are required")
            arguments = dict(arguments)
            try:
                decision = self.invoke(principal, {"run": arguments.pop("korson_run"), "tool": params.get("name"),
                                                   "key": arguments.pop("korson_key"), "arguments": arguments})
            except ValueError:
                return error(-32602, "Invalid tool arguments")
            result = {"content": [{"type": "text", "text": canonical(decision).decode()}],
                      "structuredContent": decision,
                      "isError": decision["status"] not in {"APPLIED", "SHADOW_APPLIED", "REPLAYED"}}
        else:
            return error(-32601, "Method unavailable")
        return 200, {"jsonrpc": "2.0", "id": request_id, "result": {**result, "_meta": _SERVER}}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def serve(proxy: Proxy, address: tuple[str, int]) -> ThreadingHTTPServer:
    if address[0] not in {"127.0.0.1", "localhost"}:
        raise ValueError("The reference server binds only to IPv4 loopback")

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            self.connection.settimeout(8)

        def log_message(self, format, *args) -> None:
            # Requests may carry deployment-local identifiers and credentials.
            return

        def reply(self, status: int, data: dict | bytes, content_type: str = "application/json") -> None:
            body = data if isinstance(data, bytes) else canonical(data)
            chunked = urlsplit(self.path).path == "/mcp"
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            else:
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.end_headers()
            write_response_body(self, body, chunked=chunked)

        def principal(self) -> Principal | None:
            port = self.server.server_port
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if port == 80:
                hosts.update(("127.0.0.1", "localhost"))
            origin = self.headers.get("Origin")
            if self.headers.get("Host") not in hosts or (origin and origin not in proxy.origins):
                self.reply(403, {"error": "Untrusted origin or host"})
                return None
            principal = proxy.authenticate(self.headers.get("Authorization", ""))
            if principal is None:
                self.reply(401, {"error": "Bearer authorization required"})
            return principal

        def do_GET(self) -> None:
            principal = self.principal()
            if principal is None:
                return
            path = urlsplit(self.path).path
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[:2] == ["v1", "runs"] and parts[3] == "proof":
                try:
                    proof = proxy.guard.proof(principal, parts[2], proxy.proof_key)
                except KeyError:
                    self.reply(404, {"error": "Run unavailable"})
                except (ValueError, sqlite3.Error):
                    self.reply(503, {"error": "Proof unavailable"})
                else:
                    self.reply(200, proof, "application/x-ndjson")
                return
            self.reply(405 if path == "/mcp" else 404, {"error": "Endpoint unavailable"})

        def do_POST(self) -> None:
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if (self.headers.get_content_type() != "application/json" or not 0 < size <= 64_000
                        or self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1):
                    raise ValueError("A bounded JSON body is required")
                request_body = self.rfile.read(size)
                principal = self.principal()
                if principal is None:
                    return
                payload = json.loads(request_body.decode("utf-8"), object_pairs_hook=_unique)
                if not isinstance(payload, dict):
                    raise TypeError("Expected JSON object")
                path = urlsplit(self.path).path
                if path == "/mcp":
                    status, body = proxy.mcp(principal, payload, self.headers)
                elif path == "/v1/invoke":
                    status, body = 200, proxy.invoke(principal, payload)
                elif path == "/v1/runs":
                    if not {"nodes"} <= payload.keys() <= {"nodes", "spans"}:
                        raise ValueError("Invalid graph envelope")
                    graph = Graph.from_wire(payload)
                    status, body = 201, {"run": proxy.guard.open(principal, graph.nodes, graph.spans)}
                elif path == "/v1/events":
                    if set(payload) != {"run", "resource", "sequence"}:
                        raise ValueError("Invalid change-event envelope")
                    status, body = 200, {"disposition": proxy.guard.event(
                        principal, payload["run"], payload["resource"], payload["sequence"])}
                else:
                    status, body = 404, {"error": "Endpoint unavailable"}
            except (ValueError, TypeError, AttributeError, UnicodeError, RecursionError):
                status, body = 400, {"error": "Invalid request"}
            except KeyError:
                status, body = 404, {"error": "Run or dependency unavailable"}
            except (OSError, sqlite3.Error):
                status, body = 503, {"error": "Local service unavailable"}
            self.reply(status, body)

    return ThreadingHTTPServer(address, Handler)
