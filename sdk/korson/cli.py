"""`korson` command line: shadow pilots, the commit proxy and receipt verification."""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

from .receipts import verify_chain
from .shadow import analyze, load_trace, render_markdown


def _duration(value: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd])", value.strip())
    if not match:
        raise argparse.ArgumentTypeError("Use a duration such as 90s, 30m, 48h or 2d")
    return float(match[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match[2]]


def _address(value: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    if not host or not port.isdigit():
        raise argparse.ArgumentTypeError("Use host:port, for example 127.0.0.1:8787")
    return host.strip("[]"), int(port)


def _key(name: str | None) -> bytes | None:
    if not name:
        return None
    value = os.environ.get(name)
    if value is None:
        return None
    key = value.encode()
    if len(key) < 32:
        raise SystemExit(f"{name} must hold at least 32 bytes")
    return key


def _write_report(report: dict, markdown: Path | None, as_json: Path | None) -> None:
    text = render_markdown(report)
    if markdown:
        markdown.write_text(text, encoding="utf-8")
    if as_json:
        as_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not markdown and not as_json:
        sys.stdout.write(text)


def _shadow_report(args) -> int:
    _write_report(analyze(load_trace(args.trace), probe_window_s=args.probe_window), args.markdown, args.json)
    return 0


def _shadow_demo(args) -> int:
    from .demo import run_demo

    summary = run_demo(args.out)
    print(json.dumps(summary, indent=2))
    print(f"\nReports and receipts written to {args.out.resolve()}")
    return 0


def _proxy(args) -> int:
    from .commit_proxy import CommitProxy, serve_commit_proxy
    from .store import Store

    tools = json.loads(args.mcp_tools.read_text(encoding="utf-8")) if args.mcp_tools else None
    routes: dict[str, set[str]] = {}
    for entry in args.allow_write:
        method, separator, path = entry.partition(":")
        if not separator:
            raise ValueError("Use --allow-write METHOD:/path")
        routes.setdefault(path, set()).add(method.upper())
    key = _key(args.receipt_key_env)
    if args.mode == "GUARD" and key is None:
        raise ValueError(f"Guard mode requires {args.receipt_key_env} for authenticated receipts")
    proxy = CommitProxy(args.upstream, Store(args.db), mode=args.mode, receipt_key=key,
                        unversioned=args.unversioned, tenant=args.tenant, trace=args.trace, mcp_tools=tools,
                        write_paths=routes)
    server = serve_commit_proxy(proxy, args.listen)
    Thread(target=server.serve_forever, daemon=True).start()
    host, port = server.server_address[:2]
    print(f"Commit proxy ({args.mode}) on http://{host}:{port} -> {args.upstream}", flush=True)
    started = monotonic()
    try:
        while args.duration is None or monotonic() - started < args.duration:
            sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        proxy.drain(10)
    if args.trace and (args.report or args.report_json):
        if not args.trace.exists():
            print("No traffic was recorded, so no report was written.")
            return 0
        _write_report(analyze(load_trace(args.trace)), args.report, args.report_json)
        print(f"Pilot report written to {args.report or args.report_json}")
    return 0


def _verify(args) -> int:
    summary = verify_chain(args.file.read_bytes(), _key(args.key_env))
    print(json.dumps(summary, indent=2))
    return 0


def _export(args) -> int:
    from .receipts import export
    from .store import Store

    sys.stdout.buffer.write(export(Store(args.db).receipts(args.tenant)))
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="korson", description="Commit-time state checks for tool-calling agents.")
    commands = root.add_subparsers(dest="command", required=True)

    shadow = commands.add_parser("shadow", help="Measure drift without blocking anything").add_subparsers(
        dest="shadow", required=True)
    report = shadow.add_parser("report", help="Pilot Drift & Savings Report from a JSONL trace")
    report.add_argument("trace", type=Path)
    report.add_argument("--markdown", type=Path)
    report.add_argument("--json", type=Path)
    report.add_argument("--probe-window", type=float, default=2.0, help="Seconds after a write that still count")
    report.set_defaults(run=_shadow_report)
    demo = shadow.add_parser("demo", help="Synthetic incident rollback, shadow then guarded, all on loopback")
    demo.add_argument("--out", type=Path, default=Path("korson-demo"))
    demo.set_defaults(run=_shadow_demo)

    proxy = commands.add_parser("proxy", help="Run the zero-rewrite commit proxy")
    proxy.add_argument("--upstream", required=True, help="HTTPS API or MCP server base URL (http only on loopback)")
    proxy.add_argument("--listen", type=_address, default=("127.0.0.1", 8787))
    proxy.add_argument("--mode", choices=("SHADOW", "GUARD"), default="SHADOW")
    proxy.add_argument("--allow-write", action="append", default=[], metavar="METHOD:/path",
                       help="Register an exact HTTP route with upstream atomic If-Match support")
    proxy.add_argument("--unversioned", choices=("abstain", "hash"), default="abstain",
                       help="How to treat reads without a strong ETag")
    proxy.add_argument("--db", type=Path, default=Path("korson.db"))
    proxy.add_argument("--tenant", default="pilot")
    proxy.add_argument("--trace", type=Path, help="Append a JSONL trace for the shadow report")
    proxy.add_argument("--mcp-tools", type=Path, help='JSON: {"tool": {"kind": "read"|"write", "resource": "..."}}')
    proxy.add_argument("--receipt-key-env", default="KORSON_RECEIPT_KEY",
                       help="Environment variable holding the receipt signing key")
    proxy.add_argument("--duration", type=_duration, help="Stop after this long, for example 48h")
    proxy.add_argument("--report", type=Path, help="Write the Markdown pilot report when the proxy stops")
    proxy.add_argument("--report-json", type=Path)
    proxy.set_defaults(run=_proxy)

    receipts = commands.add_parser("receipts", help="Export or verify commit receipts").add_subparsers(
        dest="receipts", required=True)
    verify = receipts.add_parser("verify")
    verify.add_argument("file", type=Path)
    verify.add_argument("--key-env", help="Environment variable holding the signing key")
    verify.set_defaults(run=_verify)
    export = receipts.add_parser("export")
    export.add_argument("--db", type=Path, default=Path("korson.db"))
    export.add_argument("--tenant", default="pilot")
    export.set_defaults(run=_export)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except ValueError as error:
        print(f"korson: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
