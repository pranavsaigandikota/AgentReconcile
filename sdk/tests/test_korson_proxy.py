import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from korson import Guard, MemoryTool, Node, Observation, Principal, Store, ToolPolicy
from korson.proxy import Proxy, serve


class ProxyTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(Path(root.name) / "proxy.db")
        actor = Principal("org", "alice")
        version = self.store.write_resource("org", "service", "v1")
        guard = Guard(self.store, {"update": MemoryTool(self.store, ToolPolicy(("service",), roots=("step",)))})
        self.run = guard.open(actor, (Node("step", reads=(Observation("service", version),)),))
        self.token = "test-client-token-example"
        proxy = Proxy(guard, {self.token: actor}, proof_key=b"test-proof-key-" * 3)
        self.server = serve(proxy, ("127.0.0.1", 0))
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def post(self, path, body, headers=None):
        request = Request(self.url + path, data=json.dumps(body).encode(), headers={
            "Authorization": "Bearer " + self.token, "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", **(headers or {}),
        })
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.headers, json.load(response)
        except HTTPError as response:
            with response:
                return response.code, response.headers, json.load(response)

    def mcp(self, method, params, **headers):
        metadata = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "contract", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        return self.post("/mcp", {"jsonrpc": "2.0", "id": 7, "method": method,
                                 "params": {**params, "_meta": metadata}}, {
            "Mcp-Protocol-Version": "2026-07-28", "Mcp-Method": method, **headers,
        })

    def test_http_and_mcp_share_guard_and_stateless_handles(self):
        self.store.write_resource("org", "service", "v2")
        params = {"run": self.run, "key": "request", "tool": "update",
                  "arguments": {"target": "service", "value": "v0"}}
        code, _, result = self.post("/v1/invoke", params)
        self.assertEqual((code, result["verdict"]), (200, "REPAIR_REQUIRED"))
        code, headers, result = self.mcp("tools/call", {"name": "update", "arguments": {
            "korson_run": self.run, "korson_key": "request", **params["arguments"],
        }}, **{"Mcp-Name": "update"})
        self.assertEqual(code, 200)
        self.assertIsNone(headers.get("Mcp-Session-Id"))
        self.assertEqual(result["result"]["structuredContent"]["verdict"], "REPAIR_REQUIRED")
        self.assertEqual(self.store.count_effects("org"), 0)

    def test_modern_discovery_and_header_validation_without_side_effect(self):
        code, _, result = self.mcp("server/discover", {})
        self.assertEqual(code, 200)
        self.assertIn("tools", result["result"]["capabilities"])
        code, _, result = self.mcp("tools/call", {"name": "update", "arguments": {
            "korson_run": self.run, "korson_key": "attempt", "target": "service", "value": "v0",
        }}, **{"Mcp-Name": "different"})
        self.assertEqual(code, 400)
        self.assertEqual(result["error"]["code"], -32020)
        self.assertEqual(self.store.count_effects("org"), 0)

    def test_missing_auth_origin_and_caller_mode_switch_fail(self):
        params = {"run": self.run, "key": "attempt", "tool": "update",
                  "arguments": {"target": "service", "value": "v0"}, "mode": "SHADOW"}
        self.assertEqual(self.post("/v1/invoke", params)[0], 400)
        self.assertEqual(self.post("/v1/invoke", params, {"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(self.post("/v1/invoke", params, {"Origin": "https://unrelated.invalid"})[0], 403)
        self.assertEqual(self.store.count_effects("org"), 0)


if __name__ == "__main__":
    unittest.main()
