"""End-to-end synthetic incident: a rollback races a hotfix, first in shadow mode, then guarded.

Everything runs in-process against a fictional checkout service on loopback; no network or vendor.
"""

import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .commit_proxy import CommitProxy, serve_commit_proxy
from .receipts import verify_chain
from .shadow import analyze, load_trace, render_markdown, synthetic_incident_trace
from .store import Store


class _Checkout:
    """Versioned resources with strong ETags and If-Match on PUT."""

    def __init__(self):
        self.lock = Lock()
        self.reset()
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def reply(self, status, payload=None, version=None):
                body = json.dumps(payload or {}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if version is not None:
                    self.send_header("ETag", f'"{version}"')
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with service.lock:
                    item = service.state.get(self.path)
                if item is None:
                    return self.reply(404)
                self.reply(200, {"value": item[0]}, item[1])

            def do_PUT(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with service.lock:
                    item = service.state.get(self.path)
                    if item is None:
                        return self.reply(404)
                    if self.headers.get("If-Match") not in {None, f'"{item[1]}"'}:
                        return self.reply(412)
                    service.state[self.path] = (body["value"], item[1] + 1)
                    service.writes.append(body["value"])
                    version = item[1] + 1
                self.reply(200, {"value": body["value"]}, version)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def reset(self):
        with self.lock:
            self.state = {"/deploy/checkout": ("v4.2", 1), "/metrics/checkout-5xx": ("error rate 9%", 1),
                          "/runbook/rollback": ("roll back to last good build", 1)}
            self.writes = []

    def hotfix(self):
        with self.lock:
            _value, version = self.state["/metrics/checkout-5xx"]
            self.state["/metrics/checkout-5xx"] = ("error rate 0.2% after hotfix", version + 1)


@contextmanager
def _serving(proxy: CommitProxy) -> Iterator[str]:
    server = serve_commit_proxy(proxy, ("127.0.0.1", 0))
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def _agent(base: str, method: str, path: str, call: str, run: str, value: str | None = None) -> tuple[int, dict]:
    data = json.dumps({"value": value}).encode() if value is not None else None
    request = Request(base + path, data=data, method=method, headers={
        "Content-Type": "application/json", "X-Korson-Run": run, "X-Korson-Tool-Call": call})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"{}")
    except HTTPError as error:
        with error:
            return error.code, json.loads(error.read() or b"{}")


def _triage(base: str, run: str) -> None:
    _agent(base, "GET", "/deploy/checkout", "toolu_deploy", run)
    _agent(base, "GET", "/metrics/checkout-5xx", "toolu_errors", run)
    _agent(base, "GET", "/runbook/rollback", "toolu_runbook", run)


def run_demo(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Use an empty output directory for the synthetic demo")
    key = secrets.token_bytes(32)
    store = Store(out / "demo.db")
    service = _Checkout()
    try:
        trace = out / "shadow-trace.jsonl"
        shadow = CommitProxy(service.url, store, mode="SHADOW", receipt_key=key, trace=trace, tenant="demo-shadow")
        with _serving(shadow) as base:
            _triage(base, "incident-1")
            service.hotfix()
            shadow_status, _ = _agent(base, "PUT", "/deploy/checkout", "toolu_rollback", "incident-1", "v4.1")
        shadow.drain(10)
        live = analyze(load_trace(trace))
        (out / "shadow-report.md").write_text(render_markdown(live), encoding="utf-8")
        (out / "shadow-report.json").write_text(json.dumps(live, indent=2), encoding="utf-8")
        recorded = analyze(synthetic_incident_trace())
        (out / "recorded-trace-report.md").write_text(render_markdown(recorded), encoding="utf-8")

        service.reset()
        guard = CommitProxy(service.url, store, receipt_key=key, tenant="demo-guard",
                            write_paths={"/deploy/checkout": {"PUT"}})
        with _serving(guard) as base:
            _triage(base, "incident-2")
            service.hotfix()
            held_status, held = _agent(base, "PUT", "/deploy/checkout", "toolu_rollback", "incident-2", "v4.1")
            _triage(base, "incident-2-replanned")
            retry_status, retry = _agent(base, "PUT", "/deploy/checkout", "toolu_rollback_2", "incident-2-replanned", "v4.1")
            _agent(base, "GET", "/deploy/checkout", "config_version", "single-resource")
            conditional_status, _ = _agent(base, "PUT", "/deploy/checkout", "independent_config_update",
                                           "single-resource", "v4.2-checked")
        receipts = guard.receipts()
        (out / "receipts.jsonl").write_bytes(receipts)
        chain = verify_chain(receipts, key)
        return {
            "shadow": {"forwarded_status": shadow_status, "stale_writes": live["writes"]["stale"],
                       "changed": live["races"][0]["changed"] if live["races"] else []},
            "guard": {"first_attempt": {"status": held_status, "verdict": held.get("verdict"),
                                        "invalidated_tool_call_ids": held.get("invalidated_tool_call_ids"),
                                        "delta": held.get("delta")},
                      "after_repair": {"status": retry_status, "reason": retry.get("reason")},
                      "independent_conditional_write_status": conditional_status, "upstream_writes": list(service.writes)},
            "recorded_trace_savings": recorded["savings"],
            "receipts": chain,
            "files": sorted(path.name for path in out.iterdir() if not path.name.startswith("demo.db")),
        }
    finally:
        service.server.shutdown()
        service.server.server_close()
