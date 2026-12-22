import json
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from korson import Store
from korson.commit_proxy import CommitProxy, serve_commit_proxy
from korson.receipts import verify_chain
from korson.shadow import analyze, load_trace
from korson.wire import write_response_body

KEY = b"proxy-receipt-key-" * 2


class Upstream:
    """A small versioned API: strong ETags, If-Match preconditions, one unversioned path and an MCP server."""

    def __init__(self):
        self.lock = Lock()
        self.resources = {"/deploy": ["v4.2", 1], "/health": ["degraded", 1], "/unversioned/notes": ["n1", 1]}
        self.writes = []
        self.hooks = []
        upstream = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *args):
                return

            def send(self, status, body=b"", etag=None):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                chunked = self.path == "/mcp"
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                else:
                    self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                if etag:
                    self.send_header("ETag", etag)
                self.end_headers()
                write_response_body(self, body, chunked=chunked)

            def do_GET(self):
                for hook in list(upstream.hooks):
                    hook(self.path)
                with upstream.lock:
                    value, version = upstream.resources[self.path]
                tag = None if self.path.startswith("/unversioned") else f'"v{version}"'
                self.send(200, json.dumps({"value": value}).encode(), tag)

            def do_PUT(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with upstream.lock:
                    current = upstream.resources[self.path]
                    expected = self.headers.get("If-Match")
                    if expected and expected != f'"v{current[1]}"':
                        return self.send(412)
                    current[0], current[1] = body["value"], current[1] + 1
                    upstream.writes.append((self.path, expected))
                    tag = f'"v{current[1]}"'
                self.send(200, b"{}", tag)

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                method, params = request["method"], request.get("params", {})
                if method == "tools/list":
                    result = {"tools": [
                        {"name": "get_deployment", "annotations": {"readOnlyHint": True}},
                        {"name": "rollback", "annotations": {"readOnlyHint": False}},
                    ]}
                elif params.get("name") == "get_deployment":
                    with upstream.lock:
                        value = upstream.resources["/deploy"][0]
                    result = {"content": [{"type": "text", "text": value}]}
                else:
                    with upstream.lock:
                        upstream.resources["/deploy"][0] = params["arguments"]["version"]
                        upstream.writes.append(("mcp:rollback", None))
                    result = {"content": [{"type": "text", "text": "rolled back"}]}
                self.send(200, json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def bump(self, path, value="changed"):
        with self.lock:
            self.resources[path][0] = value
            self.resources[path][1] += 1

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class CommitProxyTests(unittest.TestCase):
    def setUp(self):
        self.upstream = Upstream()
        self.addCleanup(self.upstream.close)
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def start(self, **options):
        proxy = CommitProxy(self.upstream.url, Store(self.root / f"{len(list(self.root.iterdir()))}.db"),
                            receipt_key=KEY, **{"write_paths": {"/deploy": {"PUT"}}, **options})
        server = serve_commit_proxy(proxy, ("127.0.0.1", 0))
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        return proxy

    def call(self, method, path, call_id, body=None, run="incident-1"):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(self.base + path, data=data, method=method, headers={
            "Content-Type": "application/json", "X-Korson-Run": run, "X-Korson-Tool-Call": call_id})
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), json.loads(response.read() or b"{}")
        except HTTPError as error:
            with error:
                return error.code, dict(error.headers), json.loads(error.read() or b"{}")

    def read_incident(self):
        self.call("GET", "/deploy", "call_deploy")
        self.call("GET", "/health", "call_health")

    def test_fresh_write_forwards_with_if_match_and_chains_a_receipt(self):
        proxy = self.start()
        self.call("GET", "/deploy", "call_deploy")
        status, headers, _ = self.call("PUT", "/deploy", "call_rollback", {"value": "v4.1"})
        self.assertEqual((status, headers["X-Korson-Verdict"]), (200, "ALLOW"))
        self.assertEqual(self.upstream.writes, [("/deploy", '"v1"')])
        exported = proxy.receipts()
        self.assertEqual(verify_chain(exported, KEY)["records"], 1)
        receipt = json.loads(exported.splitlines()[0])
        self.assertEqual(receipt["versions"]["/deploy"], {"t0": '"v1"', "t1": '"v1"'})
        self.assertEqual(receipt["effect"]["http_status"], 200)

    def test_dependency_drift_returns_repair_required_without_forwarding(self):
        self.start()
        self.read_incident()
        self.upstream.bump("/health", "recovered")
        status, _, body = self.call("PUT", "/deploy", "call_rollback", {"value": "v4.1"})
        self.assertEqual((status, body["verdict"], body["reason"]), (409, "REPAIR_REQUIRED", "VERSION_DRIFT"))
        self.assertEqual(body["invalidated_tool_call_ids"], ["call_health"])
        self.assertEqual(body["delta"], {"/health": {"t0": '"v1"', "t1": '"v2"'}})
        self.assertEqual(self.upstream.writes, [])

    def test_runs_are_isolated(self):
        self.start()
        self.read_incident()
        self.upstream.bump("/health")
        status, _, body = self.call("PUT", "/deploy", "other", {"value": "v4.1"}, run="incident-2")
        self.assertEqual((status, body["reason"]), (409, "READ_SET_UNAVAILABLE"))
        self.assertEqual(self.upstream.writes, [])

    def test_fresh_multi_resource_reads_cannot_authorize_a_single_etag_write(self):
        self.start()
        self.read_incident()
        status, _, body = self.call("PUT", "/deploy", "rollback", {"value": "v4.1"})
        self.assertEqual((status, body["reason"]), (409, "ATOMIC_PRECONDITION_UNAVAILABLE"))
        self.assertEqual(self.upstream.writes, [])

    def test_unregistered_write_is_never_forwarded(self):
        self.start(write_paths={})
        self.call("GET", "/deploy", "call_deploy")
        status, _, body = self.call("PUT", "/deploy", "rollback", {"value": "v4.1"})
        self.assertEqual((status, body["reason"]), (409, "WRITE_NOT_REGISTERED"))
        self.assertEqual(self.upstream.writes, [])

    def test_target_race_after_check_is_caught_by_conditional_apply(self):
        self.start()
        self.call("GET", "/deploy", "call_deploy")
        original = self.upstream.server.RequestHandlerClass.do_PUT
        upstream = self.upstream

        def race(handler):
            upstream.bump("/deploy", "v4.3")
            original(handler)

        self.upstream.server.RequestHandlerClass.do_PUT = race
        status, _, body = self.call("PUT", "/deploy", "call_rollback", {"value": "v4.1"})
        self.assertEqual((status, body["verdict"], body["reason"]), (409, "REPAIR_REQUIRED", "APPLY_CONFLICT"))
        self.assertEqual(body["invalidated_tool_call_ids"], ["call_deploy"])
        self.assertEqual(self.upstream.writes, [])

    def test_unversioned_dependency_escalates_unless_hash_mode_is_chosen(self):
        self.start()
        self.call("GET", "/unversioned/notes", "call_notes")
        status, _, body = self.call("PUT", "/deploy", "call_write", {"value": "v4.1"})
        self.assertEqual((status, body["verdict"], body["disposition"], body["reason"]),
                         (409, "ABSTAIN", "ESCALATE", "UNVERSIONED_DEPENDENCY"))
        self.start(unversioned="hash")
        self.call("GET", "/unversioned/notes", "call_notes")
        status, _, body = self.call("PUT", "/deploy", "call_write", {"value": "v4.1"})
        self.assertEqual((status, body["reason"]), (409, "ATOMIC_PRECONDITION_UNAVAILABLE"))
        self.call("GET", "/unversioned/notes", "call_notes_2", run="incident-3")
        self.upstream.bump("/unversioned/notes", "n2")
        status, _, body = self.call("PUT", "/deploy", "call_write_2", {"value": "v4.0"}, run="incident-3")
        self.assertEqual((status, body["verdict"]), (409, "REPAIR_REQUIRED"))
        self.assertTrue(body["delta"]["/unversioned/notes"]["t1"].startswith("sha256:"))

    def test_shadow_never_blocks_and_reports_the_race(self):
        trace = self.root / "trace.jsonl"
        proxy = self.start(mode="SHADOW", trace=trace)
        self.read_incident()
        self.upstream.bump("/health", "recovered")
        status, headers, _ = self.call("PUT", "/deploy", "call_rollback", {"value": "v4.1"})
        self.assertEqual(status, 200)
        self.assertNotIn("X-Korson-Verdict", headers)
        self.assertEqual(len(self.upstream.writes), 1)
        proxy.drain(5)
        report = analyze(load_trace(trace))
        self.assertEqual(report["writes"]["stale"], 1)
        self.assertEqual(report["races"][0]["changed"], ["/health"])
        self.assertEqual(verify_chain(proxy.receipts(), KEY)["records"], 1)

    def test_mcp_tools_call_drift_returns_structured_repair(self):
        self.start(unversioned="hash", mcp_tools={
            "get_deployment": {"kind": "read", "resource": "deployment"},
            "rollback": {"kind": "write", "resource": "deployment"},
        })

        def rpc(request_id, method, params):
            request = Request(self.base + "/mcp", data=json.dumps(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode(),
                headers={"Content-Type": "application/json", "Mcp-Session-Id": "s1"})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        self.assertEqual(len(rpc(1, "tools/list", {})["result"]["tools"]), 2)
        rpc(2, "tools/call", {"name": "get_deployment", "arguments": {},
                              "_meta": {"korson/toolCallId": "toolu_read"}})
        fresh = rpc(4, "tools/call", {"name": "rollback", "arguments": {"version": "v4.0"}})["result"]
        self.assertEqual(fresh["structuredContent"]["reason"], "ATOMIC_PRECONDITION_UNAVAILABLE")
        self.upstream.bump("/deploy", "v4.1")
        result = rpc(3, "tools/call", {"name": "rollback", "arguments": {"version": "v4.0"}})["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["verdict"], "REPAIR_REQUIRED")
        self.assertEqual(result["structuredContent"]["invalidated_tool_call_ids"], ["toolu_read"])
        self.assertEqual(self.upstream.writes, [])


if __name__ == "__main__":
    unittest.main()
