"""Versioned JSONL with externally keyed integrity verification."""

import hashlib
import hmac
import json

from .model import canonical


def export_bundle(run: str, events: list[dict], key: bytes) -> bytes:
    if len(key) < 32:
        raise ValueError("Proof keys must contain at least 32 bytes")
    rows = [{"type": "header", "schema": 1, "run": run}]
    rows.extend({"type": "event", "sequence": index, **event} for index, event in enumerate(events, 1))
    body = b"".join(canonical(row) + b"\n" for row in rows)
    footer = {"type": "manifest", "records": len(events), "algorithm": "HMAC-SHA256",
              "signature": hmac.new(key, body, hashlib.sha256).hexdigest()}
    return body + canonical(footer) + b"\n"


def verify_bundle(bundle: bytes, key: bytes) -> dict:
    if len(key) < 32 or len(bundle) > 32 * 1024 * 1024 or not bundle.endswith(b"\n"):
        raise ValueError("Invalid proof encoding or key")
    lines = bundle[:-1].split(b"\n")
    try:
        rows = [json.loads(line) for line in lines]
        header, *events, manifest = rows
        if (not isinstance(header, dict) or set(header) != {"type", "schema", "run"}
                or header["type"] != "header" or type(header["schema"]) is not int or header["schema"] != 1
                or not isinstance(header["run"], str) or not header["run"]):
            raise ValueError("Invalid proof header")
        if not events or any(
                not isinstance(event, dict) or set(event) != {"type", "sequence", "kind", "at", "data"}
                or event["type"] != "event" or type(event["sequence"]) is not int or event["sequence"] != index
                or not isinstance(event["data"], dict) or not isinstance(event["kind"], str)
                or type(event["at"]) not in (int, float)
                for index, event in enumerate(events, 1)):
            raise ValueError("Invalid proof event structure")
        if (not isinstance(manifest, dict) or set(manifest) != {"type", "records", "algorithm", "signature"}
                or manifest["type"] != "manifest" or type(manifest["records"]) is not int
                or manifest["records"] != len(events) or manifest["algorithm"] != "HMAC-SHA256"
                or not isinstance(manifest["signature"], str)
                or any(canonical(row) != line for row, line in zip(rows, lines, strict=True))):
            raise ValueError("Invalid proof manifest")
    except (TypeError, UnicodeError, KeyError) as error:
        raise ValueError("Invalid proof bundle") from error
    body = b"\n".join(lines[:-1]) + b"\n"
    # Compare canonical ASCII bytes, including for adversarial non-ASCII signatures.
    signature = hmac.new(key, body, hashlib.sha256).hexdigest().encode()
    if not hmac.compare_digest(signature, manifest["signature"].encode()):
        raise ValueError("Decision proof integrity verification failed")
    return {"run": header["run"], "records": len(events), "schema": header["schema"]}
